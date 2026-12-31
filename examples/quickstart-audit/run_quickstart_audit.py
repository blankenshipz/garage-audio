#!/usr/bin/env python3
"""Try Garage Audio in 60 seconds: audit five realistic garage systems, with no hardware and nothing to install.

Read-only and standard library only: nothing uses the network, plays sound, writes a file or applies a setting.

  python3 examples/quickstart-audit/run_quickstart_audit.py
  python3 examples/quickstart-audit/run_quickstart_audit.py --list-presets
  python3 examples/quickstart-audit/run_quickstart_audit.py --preset woodshop-biamp-horns
  python3 examples/quickstart-audit/run_quickstart_audit.py --preset unsafe-diy-rig-caught
  python3 examples/quickstart-audit/run_quickstart_audit.py --all --json
  python3 examples/quickstart-audit/run_quickstart_audit.py --preset summer-detailing-bay-sub --emit-yaml

For each persona the script puts one CamillaDSP configuration together and hands it, with the room, the drivers and the
listening session, to the advisors in garage_audio: room_acoustics, crossover_advisor, limiter_advisor,
thermal_compression_advisor, loudness_contour_advisor, hearing_safety_advisor and dsp_linter. A module that does not
fit the persona is N/A and says why.

DERIVED here, and not from the advisors:
  * the status of a module whose advisor has none: room modes are WARN with any warning; crossover and limiter are FAIL
    if the audit finds a violation and WARN with a warning;
  * the peak power for the thermal audit, which judges at most the first 240 min: that of a sine at the limiter ceiling,
    or at the clipping point of the amplifier if that is lower or if there is no limiter;
  * the five guardrails. They read the configuration itself and are hard limits: here a limiter outside -12.0 to
    -0.1 dBFS or a session above 240 min is a FAIL, also where an advisor only warns;
  * the verdict: the worst status of all modules and guardrails. With --all the worst persona decides, and as
    unsafe-diy-rig-caught has to fail, --all exits with 1.

--emit-yaml prints only the CamillaDSP snippet (mixers, filters and pipeline, without devices) of one persona. The one
of a persona that fails is printed too, marked as unsafe, so check the exit status before you use it.

The values of the personas are ILLUSTRATIVE and not measurements. Replace them with your own.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr and nothing on
stdout, also with --json. --list-presets exits with 0.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import (crossover_advisor, dsp_linter, hearing_safety_advisor, limiter_advisor,  # noqa: E402
                          loudness_contour_advisor, room_acoustics, thermal_compression_advisor)

SCHEMA_VERSION = 1
WIDTH = 100
BANNER = 'GARAGE AUDIO \N{EM DASH} 60-SECOND ZERO-HARDWARE QUICKSTART AUDIT'
ILLUSTRATIVE_NOTE = 'The persona values are ILLUSTRATIVE and not measurements. Replace them with your own.'
SAFETY_NOTE = 'Read-only: no sound was played, no file was written and no setting was applied.'
DERIVED_NOTE = 'Worked out by this script from the results of the advisors, and not by the advisors.'
ALL_NOTE = 'unsafe-diy-rig-caught has to FAIL, so --all exits with 1. That is the expected result.'

PASS, WARN, FAIL, NOT_APPLICABLE = 'PASS', 'WARN', 'FAIL', 'N/A'
SEVERITIES = (NOT_APPLICABLE, PASS, WARN, FAIL)

# The hard limits. All but the 0 dB are those of the advisors.
MAX_EQ_GAIN_DB = 0.0
LIMITER_RANGE_DBFS = (hearing_safety_advisor.LIMITER_MIN_DBFS, hearing_safety_advisor.LIMITER_MAX_DBFS)
TWEETER_HPF_FLOOR_HZ = crossover_advisor.TWEETER_HPF_FLOOR_HZ
SUBSONIC_FACTOR = limiter_advisor.SUBSONIC_FACTOR           # of the port tuning; the strictest of the advisors
PLAY_CAP_MIN = hearing_safety_advisor.MAX_PLAYBACK_DURATION_MIN

SUM_GAIN_DB = -6.03             # of left and right into one subwoofer: together just below 0 dB
MODES_BELOW_HZ = 80.0
CUT_NEAR_MODE = 0.06            # as room_acoustics matches an axial mode
SPEAKER_MODES = {'2.0': 'stereo', '2.1': '2.1', '2.2': '2.2', 'biamp-2way': 'biamp', 'biamp-2way-sub': 'biamp'}

DEFAULT_PRESET = 'weekend-mechanic-2car'
# ILLUSTRATIVE values, not measurements. ``crossover`` has the arguments of advise_crossover. In ``bands``, ``driver``
# has those of design_limiter_plan, and the other values are what the owner has set: a limiter_dbfs of None is a missing
# limiter, and a ported band without subsonic_hpf_hz has no subsonic high-pass. ``segments`` is the day of the listener.
PERSONAS = {
    'weekend-mechanic-2car': {
        'title': 'Weekend mechanic, 2-car garage',
        'description': 'A 2.1 system in a square 2-car garage, with a narrow cut on the boomy room mode.',
        'expected': WARN,
        'overview': {
            'room': '6.1 x 6.1 x 2.6 m, hard floor and bare walls',
            'rig': 'Two sealed bookshelf speakers and a sealed 12 inch subwoofer',
            'bom_tier': 'Starter: 2-channel plus sub amplifier, USB DAC and a small Linux computer',
            'problem': 'Length and width are equal, so two axial modes pile up at 56 Hz and the bass booms'},
        'room': {'length_m': 6.1, 'width_m': 6.1, 'height_m': 2.6},
        'boundaries': {'front_wall_m': 0.5, 'side_wall_m': 1.2, 'floor_m': 0.9},
        'crossover': {'topology': '2.1', 'main_driver': 'bookshelf-6.5', 'sub_driver': 'sealed-sub-12',
                      'requested_main_sub_hz': 80.0},
        'bands': {
            'main': {'limiter_dbfs': -8.5, 'driver': {'driver_preset': 'bookshelf_6in', 'enclosure': 'sealed',
                                                      'amp_power_w': 60.0, 'amp_gain_db': 26.0}},
            'sub': {'limiter_dbfs': -4.5, 'driver': {'driver_preset': 'sealed_sub_12', 'amp_power_w': 300.0,
                                                     'amp_gain_db': 26.0}}},
        'eq': [{'band': 'sub', 'freq': 56.2, 'q': 4.0, 'gain': -6.0}],
        'segments': [{'label': 'wrenching with music', 'duration_min': 180.0, 'music_spl_dba': 78.0,
                      'ambient_preset': 'quiet_garage'}]},
    'woodshop-biamp-horns': {
        'title': 'Woodshop with active horns',
        'description': 'Active bi-amped horn speakers that play over a dust collector and a table saw.',
        'expected': WARN,
        'overview': {
            'room': '8.5 x 5.2 x 3.0 m, open shop with machines',
            'rig': 'Active 2-way: ported 10 inch PA woofers and 1 inch compression drivers on horns',
            'bom_tier': 'Advanced: 4-channel DAC and one amplifier channel for each driver',
            'problem': 'Shop noise invites more volume, and no passive crossover protects the tweeters'},
        'room': {'length_m': 8.5, 'width_m': 5.2, 'height_m': 3.0},
        'boundaries': {'front_wall_m': 0.6, 'side_wall_m': 1.0, 'floor_m': 1.7},
        'crossover': {'topology': 'biamp-2way', 'main_driver': 'garage-pa-10',
                      'tweeter_driver': 'compression-driver-1in', 'requested_tweeter_hz': 1600.0},
        'bands': {
            'main': {'limiter_dbfs': -3.5, 'subsonic_hpf_hz': 45.0,
                     'driver': {'driver_preset': 'garage_pa_10', 'amp_power_w': 200.0, 'amp_gain_db': 26.0}},
            'tweeter': {'limiter_dbfs': -10.5,
                        'driver': {'driver_preset': 'compression_tweeter_1in', 'amp_power_w': 50.0,
                                   'amp_gain_db': 26.0}}},
        'eq': [{'band': 'main', 'freq': 66.0, 'q': 3.0, 'gain': -4.0}],
        'segments': [
            {'label': 'table saw', 'duration_min': 30.0, 'ambient_preset': 'table_saw', 'nrr': 27.0,
             'hpd_type': 'earmuff'},
            {'label': 'assembly with music', 'duration_min': 180.0, 'music_spl_dba': 80.0,
             'ambient_preset': 'fan_hvac'}]},
    'suburban-driveway-quiet-hours': {
        'title': 'Suburban driveway, quiet hours',
        'description': 'Quiet music at 9:30 PM with a cut-only loudness contour after ISO 226:2003.',
        'expected': PASS,
        'overview': {
            'room': 'Open garage door and driveway, 9:30 PM to 11:00 PM',
            'rig': 'Two sealed bookshelf speakers down to 55 Hz',
            'bom_tier': 'Starter: 2-channel amplifier, USB DAC and a small Linux computer',
            'problem': 'At 62 dB the bass seems to vanish, and the neighbors are asleep'},
        'crossover': {'topology': '2.0', 'main_driver': 'bookshelf-6.5'},
        'bands': {
            'main': {'limiter_dbfs': -9.0, 'driver': {'driver_preset': 'bookshelf_6in', 'enclosure': 'sealed',
                                                      'amp_power_w': 60.0, 'amp_gain_db': 26.0}}},
        'loudness': {'listening_spl_db': 62.0, 'reference_spl_db': 78.0, 'f3_hz': 55.0, 'enclosure_type': 'sealed',
                     'system_snr_db': 100.0, 'ambient_noise_dba': 40.0},
        'segments': [{'label': 'late evening', 'duration_min': 90.0, 'music_spl_dba': 62.0,
                      'ambient_spl_dba': 40.0}]},
    'summer-detailing-bay-sub': {
        'title': 'Summer detailing bay',
        'description': 'A ported 15 inch subwoofer that works all afternoon in a bay at +40 C.',
        'expected': WARN,
        'overview': {
            'room': '7.3 x 4.3 x 2.9 m, +40 C in the afternoon',
            'rig': 'Two sealed 10 inch PA speakers and a ported 15 inch subwoofer tuned to 35 Hz',
            'bom_tier': 'Mid: 2-channel amplifier, separate 500 W subwoofer amplifier and a USB DAC',
            'problem': 'A hot voice coil loses level, and below its tuning a ported cone is not held back'},
        'room': {'length_m': 7.3, 'width_m': 4.3, 'height_m': 2.9},
        'boundaries': {'front_wall_m': 0.4, 'side_wall_m': 0.9, 'floor_m': 1.3},
        'crossover': {'topology': '2.1', 'main_driver': 'garage-pa-10', 'sub_driver': 'ported-sub-15',
                      'requested_main_sub_hz': 90.0},
        'bands': {
            'main': {'limiter_dbfs': -3.5, 'driver': {'driver_preset': 'garage_pa_10', 'enclosure': 'sealed',
                                                      'amp_power_w': 200.0, 'amp_gain_db': 26.0}},
            'sub': {'limiter_dbfs': -5.5, 'subsonic_hpf_hz': 28.0,
                    'driver': {'driver_preset': 'ported_sub_15', 'amp_power_w': 500.0, 'amp_gain_db': 32.0}}},
        'eq': [{'band': 'sub', 'freq': 47.0, 'q': 4.0, 'gain': -5.0}],
        'thermal': {'band': 'sub', 'ambient_temp_c': 40.0, 'crest_factor_db': 6.0, 'aes_power_w': 500.0,
                    're_cold_ohm': 5.8, 'sensitivity_db_1w1m': 96.0, 'thermal_resistance_c_per_w': 0.5,
                    'thermal_time_constant_s': 1200.0, 'wire_material': 'copper', 'former_class': 'kapton_polyimide',
                    'qes_cold': 0.4, 'qms': 7.0},
        'segments': [{'label': 'detailing with music', 'duration_min': 210.0, 'music_spl_dba': 82.0,
                      'ambient_preset': 'fan_hvac'}]},
    'unsafe-diy-rig-caught': {
        'title': 'Unsafe DIY rig, caught in time',
        'description': 'Five speaker-killing mistakes that are caught before an amplifier is powered on.',
        'expected': FAIL,
        'overview': {
            'room': '6.0 x 4.0 x 2.5 m, concrete box',
            'rig': 'Active 2-way horns and a ported 15 inch subwoofer on an oversized amplifier',
            'bom_tier': 'Second-hand: parts without data sheets and settings copied from a forum',
            'problem': 'Bass boost, horns crossed too low, no limiter, no subsonic filter and a 6-hour party'},
        'room': {'length_m': 6.0, 'width_m': 4.0, 'height_m': 2.5},
        'boundaries': {'front_wall_m': 0.3, 'side_wall_m': 0.3},
        'crossover': {'topology': 'biamp-2way-sub', 'main_driver': 'garage-pa-10',
                      'tweeter_driver': 'compression-driver-1in', 'sub_driver': 'ported-sub-15',
                      'requested_main_sub_hz': 90.0, 'requested_tweeter_hz': 500.0},
        'bands': {
            'main': {'limiter_dbfs': None, 'driver': {'driver_preset': 'garage_pa_10', 'enclosure': 'sealed',
                                                      'amp_power_w': 200.0, 'amp_gain_db': 26.0}},
            'tweeter': {'limiter_dbfs': None, 'driver': {'driver_preset': 'compression_tweeter_1in',
                                                         'amp_power_w': 200.0, 'amp_gain_db': 26.0}},
            'sub': {'limiter_dbfs': None, 'subsonic_hpf_hz': None,
                    'driver': {'driver_preset': 'ported_sub_15', 'amp_power_w': 1200.0, 'amp_gain_db': 36.0}}},
        'eq': [{'band': 'sub', 'freq': 40.0, 'q': 1.0, 'gain': 6.0}],
        'thermal': {'band': 'sub', 'ambient_temp_c': 35.0, 'crest_factor_db': 6.0, 'aes_power_w': 500.0,
                    're_cold_ohm': 5.8, 'sensitivity_db_1w1m': 96.0, 'thermal_resistance_c_per_w': 0.5,
                    'thermal_time_constant_s': 1200.0, 'wire_material': 'copper', 'former_class': 'kapton_polyimide',
                    'qes_cold': 0.4, 'qms': 7.0},
        'segments': [{'label': 'garage party', 'duration_min': 360.0, 'music_spl_dba': 98.0,
                      'ambient_preset': 'quiet_garage'}]},
}


# ---- the system of a persona ---------------------------------------------------------------------
def worst(statuses):
    return max(statuses, key=SEVERITIES.index, default=NOT_APPLICABLE)


def exit_status(status):
    return 1 if status == FAIL else 0


def play_minutes(persona):
    """The minutes with music."""
    return math.fsum(item['duration_min'] for item in persona['segments'] if item.get('music_spl_dba') is not None)


def port_tuning_hz(band):
    """The port tuning of a ported band, or None."""
    given = band['driver']
    preset = limiter_advisor.DRIVER_PRESETS.get(given.get('driver_preset'), {})
    if given.get('enclosure', preset.get('enclosure')) != 'ported':
        return None
    return given.get('ported_tuning_hz', preset.get('ported_tuning_hz'))


def crossover_plan(persona):
    """The plan of the advisor, with the high-passes that the owner has really set, however unsafe."""
    plan = crossover_advisor.advise_crossover(**persona['crossover'])
    filters, bands = plan['camilladsp_filters'], plan['bands']
    stated = persona['crossover'].get('requested_tweeter_hz')
    if stated is not None:
        plan['crossovers']['tweeter_hz'] = plan['safety_checks']['tweeter_hpf_hz'] = stated
        for name in ('tweeter_highpass', 'main_lowpass'):
            filters[name]['parameters']['freq'] = stated
    if 'sub_subsonic' in filters:
        del filters['sub_subsonic']                 # below, as for every other band
        bands['sub'].remove('sub_subsonic')
        plan['subsonic_hpf_hz'] = persona['bands']['sub'].get('subsonic_hpf_hz')
    for name, band in persona['bands'].items():
        if band.get('subsonic_hpf_hz') is not None:
            filters[f'{name}_subsonic'] = {'type': 'BiquadCombo', 'parameters': {
                'type': 'ButterworthHighpass', 'freq': band['subsonic_hpf_hz'], 'order': 4}}
            bands[name].insert(0, f'{name}_subsonic')
    return plan


def build_config(persona, plan, loudness_filters):
    """(CamillaDSP configuration, {band: output channels}). On every output the limiter is the last filter."""
    chains = {band: list(names) for band, names in plan['bands'].items()}
    filters = dict(plan['camilladsp_filters'])
    for number, item in enumerate(persona.get('eq', ()), 1):
        name = f"{item['band']}_eq_{number}"
        filters[name] = {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': item['freq'], 'q': item['q'],
                                                          'gain': item['gain']}}
        chains[item['band']].append(name)
    filters.update(loudness_filters)
    chains['main'] += loudness_filters
    mapping, labels, channels, pipeline = [], [], {}, []
    for band, sides in plan['channels'].items():
        ceiling = persona['bands'][band]['limiter_dbfs']
        if ceiling is not None:
            filters[f'{band}_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': ceiling, 'soft_clip': False}}
            chains[band].append(f'{band}_limiter')
        channels[band] = []
        for side in sides:
            sources = [(0, SUM_GAIN_DB), (1, SUM_GAIN_DB)] if side == 'mono' else [(('left', 'right').index(side), 0.0)]
            channels[band].append(len(mapping))
            mapping.append({'dest': len(mapping), 'sources': [{'channel': source, 'gain': gain}
                                                              for source, gain in sources]})
            labels.append(f'{band}_{side}')
        pipeline.append({'type': 'Filter', 'channels': channels[band], 'names': chains[band]})
    return {'mixers': {'to_outputs': {'channels': {'in': 2, 'out': len(mapping)}, 'labels': labels,
                                      'mapping': mapping}},
            'filters': filters, 'pipeline': [{'type': 'Mixer', 'name': 'to_outputs'}, *pipeline]}, channels


def band_chain(config, channels, band):
    """The [(name, filter)] of one band, in the order of the pipeline."""
    wanted = set(channels.get(band, ()))
    return [(name, config['filters'][name]) for step in config.get('pipeline', ())
            if step['type'] == 'Filter' and wanted & set(step['channels']) for name in step['names']]


def highpasses(chain):
    return [(name, item) for name, item in chain if item['parameters'].get('type', '').endswith('Highpass')]


# ---- modules -------------------------------------------------------------------------------------
def _module(name, title, status, summary, **more):
    """``findings`` are (severity, text); ``figures`` are numbers of the advisor."""
    findings = [{'severity': severity, 'message': text} for severity, text in more.get('findings', ())]
    return {'module': name, 'title': title, 'status': status, 'summary': summary, 'figures': more.get('figures', {}),
            'findings': findings, 'guidance': list(dict.fromkeys(more.get('guidance', ())))}


def _texts(violations, warnings):
    return [*((FAIL, text) for text in violations), *((WARN, text) for text in warnings)]


def _count(number, noun):
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _room_module(persona):
    title = 'Room Modes'
    if 'room' not in persona:
        return _module('room_modes', title, NOT_APPLICABLE, 'Open air: there is no closed room to model.')
    report = room_acoustics.analyze_room_modes(**persona['room'])
    sbir = room_acoustics.analyze_sbir(**persona['boundaries'])
    axial = [mode for mode in report['modes'] if mode['kind'] == 'axial' and mode['frequency_hz'] <= MODES_BELOW_HZ]
    counts = {}
    for mode in axial:
        text = f"{mode['frequency_hz']:.1f}"
        counts[text] = counts.get(text, 0) + 1
    summary = f'Axial modes below {MODES_BELOW_HZ:g} Hz: ' + ', '.join(
        text + (f' (x{number})' if number > 1 else '') for text, number in counts.items()) + ' Hz.'
    matched = []
    for item in persona.get('eq', ()):
        near = [mode for mode in axial if abs(item['freq'] / mode['frequency_hz'] - 1) <= CUT_NEAR_MODE]
        if near and item['gain'] < 0:
            mode = min(near, key=lambda found: abs(found['frequency_hz'] - item['freq']))
            matched.append({'eq_hz': item['freq'], 'gain_db': item['gain'], 'mode': mode['label'],
                            'mode_hz': mode['frequency_hz']})
            summary += f" A cut of {item['gain']:g} dB at {item['freq']:g} Hz targets mode {mode['label']}."
    warnings = [*report['warnings'], *sbir['warnings']]
    return _module('room_modes', title, WARN if warnings else PASS, summary, findings=_texts((), warnings),
                   guidance=['Move the subwoofer or the seat first, then lower what is left with a narrow cut.',
                             report['safety_rule']] if warnings else (),
                   figures={'axial_modes_hz': [mode['frequency_hz'] for mode in axial], 'cuts_on_modes': matched,
                            'schroeder_hz': report['schroeder']['frequency_hz'],
                            'sbir_nulls_hz': {item['boundary']: item['null_hz'] for item in sbir['boundaries']}})


def _crossover_module(plan):
    audit = crossover_advisor.audit_crossover_plan(plan)
    # The advisor raises a corner that is too low, but this plan has the one that the owner has set.
    warnings = [text for text in dict.fromkeys([*plan['warnings'], *audit['warnings']])
                if text not in plan['safety_enforced']]
    corners, floor = plan['crossovers'], plan['safety_checks']['tweeter_hpf_floor_hz']
    names = {'main_sub_hz': 'main/sub', 'tweeter_hz': 'tweeter'}
    texts = [f'{label} at {corners[key]:g} Hz' for key, label in names.items() if key in corners]
    status = FAIL if not audit['safe'] else WARN if warnings else PASS if corners else NOT_APPLICABLE
    summary = (f"{plan['topology']} with {plan['slope']}: {', '.join(texts)}, trims only cut." if corners else
               'No active crossover: the passive speaker does the splitting.')
    if not audit['safe']:
        summary += f" {_count(len(audit['violations']), 'violation')}."
    return _module('crossover', 'Crossover', status, summary, findings=_texts(audit['violations'], warnings),
                   guidance=[f'Raise the tweeter high-pass to at least {floor:g} Hz.']
                   if plan['safety_enforced'] else (),
                   figures={'topology': plan['topology'], 'slope': plan['slope'], 'crossovers_hz': dict(corners),
                            'trims_db': dict(plan['trims_db'])})


def limiter_plans(persona, config, channels):
    """{band: (plan of the advisor, the same plan with what the owner has really set)}."""
    plans = {}
    for name, band in persona['bands'].items():
        given = dict(band['driver'])
        floor, tuning, corner = None, port_tuning_hz(band), band.get('subsonic_hpf_hz')
        if tuning is not None:
            floor = SUBSONIC_FACTOR * tuning
            given['subsonic_hpf_hz'] = corner if corner is not None and corner >= floor else None
        stated_tweeter = persona['crossover'].get('requested_tweeter_hz') if name == 'tweeter' else None
        if stated_tweeter is not None:
            given['tweeter_hpf_hz'] = max(stated_tweeter, TWEETER_HPF_FLOOR_HZ)
        design = limiter_advisor.design_limiter_plan(**given)
        chain = [(key, item) for key, item in band_chain(config, channels, name)]
        passes = highpasses(chain)
        ceiling = band['limiter_dbfs']
        kept = [*passes, *(item for item in chain if item[1]['type'] == 'Limiter')]
        stated = {**design,
                  'parameters': {**design['parameters'], 'tweeter_hpf_hz': stated_tweeter,
                                 'subsonic_hpf_hz': corner},
                  'limiter': {**design['limiter'], 'enabled': ceiling is not None, 'clip_limit': ceiling},
                  'filters': [{'name': key, 'type': 'highpass', 'enabled': True, 'freq_hz': item['parameters']['freq'],
                               'order': item['parameters']['order'], 'alignment': item['parameters']['type']}
                              for key, item in passes],
                  # The high-passes and the limiter of the configuration; the linter judges the whole chain.
                  'camilladsp_preview': {'applied': False, 'filters': dict(kept), 'pipeline': [
                      {'type': 'Filter', 'channels': [0], 'names': [key for key, _ in kept]}]}}
        plans[name] = design, stated
    return plans


def _limiter_module(plans):
    findings, figures, texts, guidance = [], {}, [], []
    for name, (design, stated) in plans.items():
        audit = limiter_advisor.audit_limiter_plan(stated)
        # The audit always asks to compare the ratings with the data sheets; only what the design does not get counts.
        known = limiter_advisor.audit_limiter_plan(design)['warnings']
        findings += _texts([f'{name}: {text}' for text in audit['violations']],
                           [f'{name}: {text}' for text in (*design['warnings'], *(
                               item for item in audit['warnings'] if item not in known))])
        ceiling, highest = stated['limiter']['clip_limit'], design['limiter']['clip_limit']
        corner = stated['parameters']['subsonic_hpf_hz']
        ported = design['enclosure'] == 'ported'
        text = f"{name} {'without limiter' if ceiling is None else f'{ceiling:g} dBFS'} (at most {highest:g})"
        if ported:
            text += ', no subsonic HPF' if corner is None else f', subsonic HPF {corner:g} Hz'
        texts.append(text)
        figures[name] = {'limiter_dbfs': ceiling, 'highest_safe_dbfs': highest, 'enclosure': design['enclosure'],
                         'port_tuning_hz': design['parameters']['ported_tuning_hz'], 'subsonic_hpf_hz': corner,
                         'safe': audit['safe']}
        if not audit['safe']:
            advice = f'{name}: set the limiter to {highest:g} dBFS or lower'
            if ported:
                advice += f" and a subsonic high-pass to {design['parameters']['subsonic_hpf_hz']:g} Hz"
            guidance.append(advice + '.')
    findings.sort(key=lambda item: item[0] != FAIL)
    return _module('limiter', 'Limiter & Subsonic HPF', worst([PASS, *(item[0] for item in findings)]),
                   '; '.join(texts) + '.', findings=findings, figures=figures, guidance=guidance)


def peak_drive_w(persona, plans):
    """The peak power into the DC resistance at the limiter ceiling, or where the amplifier clips."""
    band = persona['thermal']['band']
    voltages = plans[band][0]['voltages']
    ceiling = persona['bands'][band]['limiter_dbfs']
    volts = min(voltages['driver_full_scale_vrms'] * 10 ** ((ceiling or 0.0) / 20),
                voltages['driver_full_scale_after_clipping_vrms'])
    return 2 * volts ** 2 / persona['thermal']['re_cold_ohm']


def _advisor_findings(report):
    """(severity, message) of a report with findings, the failures first."""
    return _texts(report['violations'], report['warnings'])


def _thermal_module(persona, plans):
    title = 'Thermal Compression'
    if 'thermal' not in persona:
        return _module('thermal', title, NOT_APPLICABLE, 'No voice-coil data for this persona.')
    given = {key: value for key, value in persona['thermal'].items() if key != 'band'}
    ceiling, minutes = persona['bands'][persona['thermal']['band']]['limiter_dbfs'], play_minutes(persona)
    report = thermal_compression_advisor.audit_thermal_compression(
        **given, peak_drive_w=peak_drive_w(persona, plans), session_minutes=min(minutes, PLAY_CAP_MIN),
        limiter_dbfs=ceiling).to_dict()
    heat, loss = report['temperature'], report['compression']
    summary = (f"At +{given['ambient_temp_c']:g} C the coil reaches {heat['t_vc_c']:.0f} C "
               f"of {heat['former_max_c']:g} C and costs {loss['compression_db']:.1f} dB.")
    if minutes > PLAY_CAP_MIN:
        summary += f' Only the first {PLAY_CAP_MIN:g} min are judged.'
    # Without a limiter the advisor counts its advice from an assumed ceiling, which would mislead.
    guidance = report['recommendations'] if ceiling is not None else [
        'Set the limiter first, as the limiter module says, and audit again.']
    return _module('thermal', title, report['status'], summary, findings=_advisor_findings(report),
                   guidance=guidance if report['status'] != PASS else (),
                   figures={'ambient_temp_c': given['ambient_temp_c'], 'coil_temp_c': heat['t_vc_c'],
                            'coil_limit_c': heat['former_max_c'], 'compression_db': loss['compression_db'],
                            'peak_drive_w': report['inputs']['peak_drive_w'],
                            'judged_minutes': report['inputs']['session_minutes']})


def loudness_report(persona):
    if 'loudness' not in persona:
        return None
    return loudness_contour_advisor.audit_loudness_contour(
        **persona['loudness'], session_minutes=play_minutes(persona),
        limiter_dbfs=persona['bands']['main']['limiter_dbfs']).to_dict()


def loudness_filters(report):
    """The shelves and peaks; the high-pass and the limiter come from the bands of the persona."""
    if report is None:
        return {}
    filters = loudness_contour_advisor.assert_cut_only(report['eq']['camilladsp_filters'])
    return {name: item for name, item in filters.items() if item['type'] == 'Biquad'}


def _loudness_module(report):
    title = 'Loudness Contour'
    if report is None:
        return _module('loudness', title, NOT_APPLICABLE, 'Played near its reference level: nothing to compensate.')
    given = report['inputs']
    return _module('loudness', title, report['status'],
                   f"{given['listening_spl_db']:g} dB against {given['reference_spl_db']:g} dB, ISO 226:2003: the "
                   f"midrange is cut by {report['midrange_cut_db']:.1f} dB, the bass is never boosted.",
                   findings=_advisor_findings(report), guidance=report['recommendations'],
                   figures={name: report[name] for name in ('midrange_cut_db', 'residual_snr_db',
                                                            'headroom_margin_db')})


def _hearing_module(persona):
    ceiling = persona['bands']['main']['limiter_dbfs']
    given = {} if ceiling is None else {'limiter_dbfs': ceiling}
    report = hearing_safety_advisor.audit_hearing_safety(segments=persona['segments'], **given).to_dict()
    totals, minutes = report['totals'], play_minutes(persona)
    summary = (f"NIOSH dose {totals['niosh_dose_pct']:.0f} %, at most {totals['max_effective_spl_dba']:.0f} dBA at the "
               f'ear, {minutes:g} of {PLAY_CAP_MIN:g} min of playback.')
    status = report['status'].upper()
    return _module('hearing', 'Hearing & 240-min Play Cap', status, summary, findings=_advisor_findings(report),
                   guidance=report['recommendations'] if status != PASS else (),
                   figures={'niosh_dose_pct': totals['niosh_dose_pct'],
                            'max_effective_spl_dba': totals['max_effective_spl_dba'], 'play_minutes': minutes,
                            'play_cap_minutes': PLAY_CAP_MIN})


def lint_config(persona, config, channels):
    """The report of the linter, which is told what every output feeds."""
    ported = {name: tuning for name, band in persona['bands'].items() if (tuning := port_tuning_hz(band)) is not None}
    return dsp_linter.lint_dsp_config(
        config, speaker_mode=SPEAKER_MODES[persona['crossover']['topology']],
        tweeter_channels=channels.get('tweeter'),
        ported_sub_channels=[index for name in ported for index in channels.get(name, ())] or None,
        port_tuning_hz=max(ported.values(), default=None))


def _linter_module(report):
    checks = [item for item in report['checks'] if item['status'] != 'skipped']
    passed = sum(item['status'] == 'pass' for item in checks)
    summary = f"{passed} of {len(checks)} checks passed on {_count(len(report['channels']), 'output')}."
    if report['channels']:
        highest = round(max(item['peak_gain_db'] for item in report['channels']), 1)
        summary += f" Highest gain of a chain {f'{highest:+g}' if highest else '0'} dB."
    return _module('dsp_linter', 'CamillaDSP Safety Linter', report['verdict'].upper(), summary,
                   findings=_texts(report['violations'], report['warnings']), guidance=report['recommendations'],
                   figures={'checks': {item['name']: item['status'] for item in report['checks']}})


def _guarded(name, title, function, *args):
    """A module whose advisor refuses the values has failed: what cannot be judged is not safe."""
    try:
        return function(*args)
    except ValueError as error:
        text = ' '.join(str(error).split())
        return _module(name, title, FAIL, f'Refused by the advisor: {text}', findings=[(FAIL, text)])


# ---- guardrails ----------------------------------------------------------------------------------
def _guardrail(name, title, limit, status, measured, fix=None):
    return {'guardrail': name, 'title': title, 'limit': limit, 'status': status, 'measured': measured,
            'fix': fix if status == FAIL else None}


def _lint_failed(lint, check):
    return any(item['name'] == check and item['status'] == 'fail' for item in lint['checks'])


def all_gains(config):
    """[(gain in dB, where)] of every filter and mixer."""
    found = [(item['parameters']['gain'], name) for name, item in config.get('filters', {}).items()
             if 'gain' in item['parameters']]
    return found + [(source['gain'], f'mixer {name}') for name, mixer in config.get('mixers', {}).items()
                    for row in mixer['mapping'] for source in row['sources']]


def check_cut_only(config, lint):
    gains = all_gains(config)
    highest, where = max(gains, default=(None, None), key=lambda item: item[0])
    # The linter adds what single gains do not show, like filters that add up. It skips checks it cannot make.
    unverified = _lint_failed(lint, 'cut_only') or not lint['channels']
    ok = highest is not None and highest <= MAX_EQ_GAIN_DB and not unverified
    if highest is None:
        text = 'no configuration to check'
    elif highest > MAX_EQ_GAIN_DB:
        text = f'{highest:+g} dB in {where}'
    else:
        text = f'highest gain {highest + 0.0:g} dB' + (', but the whole chain is not cut-only' if unverified else '')
    return _guardrail('cut_only_eq', 'Cut-only EQ', '<= 0 dB', PASS if ok else FAIL, text,
                      'Remove the boost and cut what is too loud instead.')


def check_limiter(persona, config, channels, lint):
    low, high = LIMITER_RANGE_DBFS
    ceilings, wrong = [], []
    for name in persona['bands']:
        chain = band_chain(config, channels, name)
        last = chain[-1][1] if chain else {'type': None}
        if last['type'] != 'Limiter':
            wrong.append(f'{name}: no limiter')
            continue
        ceiling = last['parameters']['clip_limit']
        ceilings.append(f'{name} {ceiling:g}')
        if not low <= ceiling <= high:
            wrong.append(f'{name}: {ceiling:g} dBFS')
    ok = not wrong and not _lint_failed(lint, 'limiter')
    return _guardrail('limiter_range', 'Limiter on every output', f'{low:.1f}..{high:.1f} dBFS', PASS if ok else FAIL,
                      '; '.join(wrong) if wrong else ', '.join(ceilings) + ' dBFS',
                      f'End every output with a limiter from {low:.1f} to {high:.1f} dBFS.')


def _corner(config, channels, band):
    """The highest corner of the high-passes of a band, or None."""
    return max((item['parameters']['freq'] for _, item in highpasses(band_chain(config, channels, band))), default=None)


def check_tweeter(persona, config, channels, lint):
    title, limit = 'Tweeter HPF', f'>= {TWEETER_HPF_FLOOR_HZ:g} Hz'
    if 'tweeter' not in persona['bands']:
        return _guardrail('tweeter_hpf', title, limit, NOT_APPLICABLE, 'no output drives a tweeter directly')
    corner = _corner(config, channels, 'tweeter')
    ok = corner is not None and corner >= TWEETER_HPF_FLOOR_HZ and not _lint_failed(lint, 'tweeter_highpass')
    return _guardrail('tweeter_hpf', title, limit, PASS if ok else FAIL,
                      'no high-pass' if corner is None else f'high-pass at {corner:g} Hz',
                      f'Move the tweeter high-pass to at least {TWEETER_HPF_FLOOR_HZ:g} Hz and twice its resonance.')


def check_subsonic(persona, config, channels, lint):
    title, limit = 'Ported subsonic HPF', f'>= {SUBSONIC_FACTOR:g} x tuning'
    ported = {name: tuning for name, band in persona['bands'].items() if (tuning := port_tuning_hz(band)) is not None}
    if not ported:
        return _guardrail('ported_subsonic_hpf', title, limit, NOT_APPLICABLE, 'no ported box in this system')
    texts, ok, floors = [], not _lint_failed(lint, 'subsonic_highpass'), []
    for name, tuning in ported.items():
        corner, floor = _corner(config, channels, name), SUBSONIC_FACTOR * tuning
        floors.append(f'{name} at least {floor:g} Hz')
        ok = ok and corner is not None and corner >= floor
        texts.append(f"{name}: {'no high-pass' if corner is None else f'{corner:g} Hz'}, port at {tuning:g} Hz")
    return _guardrail('ported_subsonic_hpf', title, limit, PASS if ok else FAIL, '; '.join(texts),
                      f"Add a subsonic high-pass: {', '.join(floors)}.")


def check_play_cap(minutes):
    return _guardrail('play_cap', '4-hour play cap', f'<= {PLAY_CAP_MIN:g} min',
                      PASS if minutes <= PLAY_CAP_MIN else FAIL, f'{minutes:.10g} min of playback',
                      f'Stop playback after {PLAY_CAP_MIN:g} min.')


# ---- audit ---------------------------------------------------------------------------------------
def audit_persona(persona, name='custom'):
    """The whole result of one persona as plain JSON data."""
    config, channels, plans, loudness, plan = {}, {}, {}, None, None
    modules = [_guarded('room_modes', 'Room Modes', _room_module, persona)]

    def crossover():
        nonlocal plan
        plan = crossover_plan(persona)
        return _crossover_module(plan)

    def contour():
        nonlocal loudness
        loudness = loudness_report(persona)
        return _loudness_module(loudness)

    def limiter():
        plans.update(limiter_plans(persona, config, channels))
        return _limiter_module(plans)

    def thermal():
        if 'thermal' in persona and not plans:
            raise ValueError('the limiter plan is missing, so the drive is not known')
        return _thermal_module(persona, plans)

    modules.append(_guarded('crossover', 'Crossover', crossover))
    contour_module = _guarded('loudness', 'Loudness Contour', contour)
    if plan is not None:
        config, channels = build_config(persona, plan, loudness_filters(loudness))
    modules += [_guarded('limiter', 'Limiter & Subsonic HPF', limiter),
                _guarded('thermal', 'Thermal Compression', thermal), contour_module,
                _guarded('hearing', 'Hearing & 240-min Play Cap', _hearing_module, persona)]
    lint = lint_config(persona, config, channels)
    modules.append(_linter_module(lint))
    guardrails = [check_cut_only(config, lint), check_limiter(persona, config, channels, lint),
                  check_tweeter(persona, config, channels, lint), check_subsonic(persona, config, channels, lint),
                  check_play_cap(play_minutes(persona))]
    status = worst(item['status'] for item in (*modules, *guardrails))
    return {'preset': name, 'title': persona['title'], 'description': persona['description'],
            'overview': dict(persona['overview']), 'expected_status': persona['expected'], 'status': status,
            'ok': status != FAIL, 'exit_status': exit_status(status), 'guardrails': guardrails, 'modules': modules,
            'camilladsp_config': config}


def audit_preset(name):
    return audit_persona(PERSONAS[name], name)


def _status_counts(items):
    statuses = [item['status'] for item in items]
    return {status: statuses.count(status) for status in reversed(SEVERITIES)}


def _payload(mode, status, **parts):
    return {'schema_version': SCHEMA_VERSION, 'kind': 'quickstart_audit', 'mode': mode, 'read_only': True,
            'applied': False, 'live_sound_changed': False, 'status': status, 'ok': status != FAIL,
            'exit_status': exit_status(status), 'illustrative': ILLUSTRATIVE_NOTE, **parts}


def single_payload(result):
    return _payload('single', result['status'], guardrails=result['guardrails'], result=result, derived={
        'module_counts': _status_counts(result['modules']), 'guardrail_counts': _status_counts(result['guardrails']),
        'failed_guardrails': [item['guardrail'] for item in result['guardrails'] if item['status'] == FAIL],
        'as_expected': result['status'] == result['expected_status'], 'note': DERIVED_NOTE})


def all_payload(results):
    """All personas. The worst one decides."""
    guardrails = []
    for items in zip(*(result['guardrails'] for result in results)):
        guardrails.append({**{key: items[0][key] for key in ('guardrail', 'title', 'limit')},
                           'status': worst(item['status'] for item in items),
                           'personas': {result['preset']: item['status'] for result, item in zip(results, items)}})
    return _payload('all', worst(result['status'] for result in results), guardrails=guardrails, personas=results,
                    derived={'persona_count': len(results), 'status_counts': _status_counts(results),
                             'as_expected': all(item['status'] == item['expected_status'] for item in results),
                             'expected_exit_note': ALL_NOTE, 'note': DERIVED_NOTE})


# ---- YAML ----------------------------------------------------------------------------------------
def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is str:
        return value if re.fullmatch(r'[A-Za-z]+(_[A-Za-z0-9]+)*', value) else json.dumps(value)
    if type(value) is int:
        return str(value)
    text = f'{value:.6f}'.rstrip('0')               # never 1e-05, which YAML 1.1 reads as a text
    return text + '0' if text.endswith('.') else text


def _yaml_lines(value, indent=''):
    """The lines of an object in block style; lists of scalars are in one line."""
    lines = []
    for key, item in value.items():
        if isinstance(item, dict):
            lines += [f'{indent}{key}:', *_yaml_lines(item, indent + '  ')]
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            lines.append(f'{indent}{key}:')
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + '    ')
                lines += [f'{indent}  - {first.lstrip()}', *rest]
        elif isinstance(item, list):
            lines.append(f"{indent}{key}: [{', '.join(map(_scalar, item))}]")
        else:
            lines.append(f'{indent}{key}: {_scalar(item)}')
    return lines


def render_yaml(result):
    head = [f"# Garage Audio quickstart persona {result['preset']}, audit verdict {result['status']}."]
    if result['ok']:
        head.append('# Preview only, not applied. Illustrative values: merge it with your devices and audit it again.')
    else:
        failed = [item['guardrail'] for item in result['guardrails'] if item['status'] == FAIL]
        head += ['# UNSAFE: DO NOT LOAD. Printed only to show what was caught.',
                 *([f"# Failed guardrails: {', '.join(failed)}."] if failed else [])]
    return '\n'.join([*head, *_yaml_lines(result['camilladsp_config'])])


# ---- text ----------------------------------------------------------------------------------------
MAX_LINES = 3                   # findings and guidance of each module in the text; the JSON has all of them


def _wrap(text, first='  ', rest=None):
    rest = ' ' * len(first) if rest is None else rest
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=rest, break_on_hyphens=False)


def _row(status, title, text):
    return _wrap(text, f"  {f'[{status}]':<7}{title:<28}")


def _heading(text):
    return ['', text, '-' * WIDTH]


def _capped(texts):
    """The first texts, and how many more there are."""
    more = len(texts) - MAX_LINES
    return [*texts[:MAX_LINES], *([f'and {more} more, see --json'] if more > 0 else [])]


def _banner():
    return ['=' * WIDTH, BANNER, '=' * WIDTH]


def _persona_lines(result):
    overview = result['overview']
    lines = _wrap(f"PERSONA  {result['preset']}: {result['title']}", '', ' ' * 9)
    for label, key in (('Room', 'room'), ('Rig', 'rig'), ('BOM tier', 'bom_tier'), ('Problem', 'problem')):
        lines += _wrap(overview[key], f'  {label:<10}')
    lines += _heading('MODULES')
    for item in result['modules']:
        lines += _row(item['status'], item['title'], item['summary'])
    lines += _heading('SAFETY SCORECARD: 5 HARD GUARDRAILS')
    for item in result['guardrails']:
        lines += _row(item['status'], item['title'], f"{item['limit']:<20} {item['measured']}")
        if item['fix']:
            lines += _wrap(item['fix'], ' ' * 37 + 'Fix: ')
    noted = [item for item in result['modules'] if item['status'] in (WARN, FAIL)]
    if noted:
        lines += _heading('FINDINGS AND GUIDANCE')
        for item in noted:
            lines.append(f"  {item['title']}")
            for text in _capped([f"{found['severity']}: {found['message']}" for found in item['findings']]):
                lines += _wrap(text, '    - ')
            for text in _capped(item['guidance']):
                lines += _wrap(text, '    > ')
    return lines


VERDICTS = {PASS: 'every check that applies has passed.', WARN: 'no hard limit is broken, but read the guidance first.',
            FAIL: 'do NOT power on the amplifier before this is fixed.'}


def _verdict(result):
    return f"{result['status']}: {VERDICTS[result['status']]}"


def render_text(result):
    return '\n'.join([*_banner(), *_persona_lines(result), '', '=' * WIDTH, f'OVERALL VERDICT  {_verdict(result)}',
                      '=' * WIDTH, *_wrap(ILLUSTRATIVE_NOTE, ''), *_wrap(SAFETY_NOTE, '')])


def render_all(payload):
    lines = _banner()
    for result in payload['personas']:
        lines += [*_persona_lines(result), '', f'  VERDICT  {_verdict(result)}', '', '=' * WIDTH]
    lines += ['SUMMARY', f"  {'Persona':<32}{'Verdict':<9}{'Expected':<10}{'Exit':<6}Guardrails"]
    for result in payload['personas']:
        counts = _status_counts(result['guardrails'])
        text = ', '.join(f'{counts[status]} {status}' for status in (PASS, FAIL, NOT_APPLICABLE) if counts[status])
        lines.append(f"  {result['preset']:<32}{result['status']:<9}{result['expected_status']:<10}"
                     f"{result['exit_status']:<6}{text}")
    return '\n'.join([*lines, '', f"WORST VERDICT  {payload['status']}, exit status {payload['exit_status']}",
                      *_wrap(ALL_NOTE, ''), '=' * WIDTH, *_wrap(ILLUSTRATIVE_NOTE, ''), *_wrap(SAFETY_NOTE, '')])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    if as_json:
        return as_json_text(_payload('list-presets', PASS, guardrails=[], default=DEFAULT_PRESET, personas=[
            {'preset': name, 'title': item['title'], 'description': item['description'],
             'expected_status': item['expected'], 'expected_exit_status': exit_status(item['expected'])}
            for name, item in PERSONAS.items()], derived={'persona_count': len(PERSONAS), 'note': DERIVED_NOTE}))
    lines = [*_wrap(ILLUSTRATIVE_NOTE, ''), 'Personas, with the expected verdict:']
    for name, item in PERSONAS.items():
        default = ' (default)' if name == DEFAULT_PRESET else ''
        lines += _wrap(f"{name} [{item['expected']}]{default}: {item['description']}", '  ', '      ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        text.encode(getattr(sys.stdout, 'encoding', None) or 'utf-8')
    except UnicodeEncodeError:                      # an ASCII terminal has no dash of this length
        text = text.replace('\N{EM DASH}', '-')
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        line = ''.join(char if char.isprintable() else '?' for char in ' '.join(message.split()))
        self.exit(2, f'error: {line}\n')

    def print_help(self, file=None):
        if file is None:
            emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def build_parser():
    presets = '\n'.join('\n'.join(_wrap(f"{name}: {item['description']}", '  ', '      '))
                        for name, item in PERSONAS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='%(prog)s [--preset NAME] [--json | --emit-yaml] | --all [--json] | --list-presets [--json]',
        description='Try Garage Audio in 60 seconds: audit five realistic garage systems without any hardware.\n'
                    'Read-only: uses no network, plays nothing, writes no file, applies nothing.',
        epilog=f'personas (illustrative values, not measurements):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL, also of --all, as one persona has to fail\n'
               '  2  invalid input')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PERSONAS), metavar='NAME',
                       help=f'the persona to audit, see below (default: {DEFAULT_PRESET})')
    start.add_argument('--all', action='store_true', help='audit every persona; the worst verdict decides')
    start.add_argument('--list-presets', action='store_true', help='list the personas and exit')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print only the CamillaDSP YAML snippet; not with --all, --list-presets or --json')
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.emit_yaml:
        for given, name in ((args.all, '--all'), (args.list_presets, '--list-presets'), (args.json, '--json')):
            if given:
                parser.error(f'--emit-yaml: cannot be combined with {name}')
    if args.list_presets:
        text, code = list_presets(args.json), 0
    elif args.all:
        payload = all_payload([audit_preset(name) for name in PERSONAS])
        text, code = as_json_text(payload) if args.json else render_all(payload), payload['exit_status']
    else:
        result = audit_preset(args.preset or DEFAULT_PRESET)
        code = result['exit_status']
        if args.emit_yaml:
            text = render_yaml(result)
        else:
            text = as_json_text(single_payload(result)) if args.json else render_text(result)
    emit(text)
    return code


if __name__ == '__main__':
    sys.exit(main())
