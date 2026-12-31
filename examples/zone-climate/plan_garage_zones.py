#!/usr/bin/env python3
"""Plan garage audio over several zones: playback sync, an open garage door, and heat, cold and condensation.

Read-only and standard library only: nothing uses the network, plays sound, writes a file or applies a setting. The only
file ever read is the one given with --zones-file.

  python3 examples/zone-climate/plan_garage_zones.py
  python3 examples/zone-climate/plan_garage_zones.py --preset winter-condensation-fail --equipment-surface-temp-c 5
  python3 examples/zone-climate/plan_garage_zones.py --driveway-distance-m 8 --neighbor-distance-m 30 --json
  python3 examples/zone-climate/plan_garage_zones.py --mode music --zones-json '{"zones":[
      {"zone_id":"garage","preset":"snapcast_local"},{"zone_id":"patio","preset":"airplay2"}]}'

Every figure, limit and verdict comes from three advisors, and each result goes through the audit of its own module.
What they check, and what they do not:
  * garage_audio.zone_sync adds up the stated latency of 2 to 16 zones and delays each one, by at most 1000 ms, to match
    the slowest. It does not measure anything: calibrate with real arrival times (--calibration-json). It has no
    status of its own, so here a failed audit is FAIL, a warning is WARN and anything else PASS;
  * garage_audio.open_door_advisor estimates the level on the driveway and at one neighbor from distance, aim and a thin
    fence, and the loss of bass by the open door. It knows no wind, reflections or other houses, and its noise limits
    are typical values, not your local rules. It always warns about the bass, so an open door is never PASS;
  * garage_audio.environment_advisor judges condensation, cold, heat, dust and humidity for the stated climate. It does
    not forecast weather, and the data sheet of the equipment comes first.

This script only carries values from one advisor to the next, so that the sections fit together:
  * the source level of the neighbor check is what the coverage advisor gives for its reference distance in front of the
    bay, at the gain that reaches the driveway target, or at the present gain if the target is out of reach.
    --source-spl-dba replaces it by a measured level;
  * the present climate is one of two seasons, winter or summer (--season). --ambient-temp-c, --relative-humidity-pct
    and --equipment-surface-temp-c belong to it. If the other season is known too, the two are compared, and trouble in
    either counts;
  * --room-modes-hz and --port-tuning-hz are measured at the baseline climate. The season comparison gets the values
    that the advisor gives for winter.

The status of a section is the worst of its parts, and the overall status the worst of the sections. A section that the
preset does not have is SKIPPED, and its options are refused.

The presets are ILLUSTRATIVE, MADE-UP EXAMPLE VALUES and not measurements. Replace them with your own by the options.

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
from garage_audio import environment_advisor as climate  # noqa: E402
from garage_audio import open_door_advisor as door  # noqa: E402
from garage_audio import zone_sync as sync  # noqa: E402
from garage_audio.target_curves import TargetCurveError, read_json_file  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
PASS, WARN, FAIL, SKIPPED = 'PASS', 'WARN', 'FAIL', 'SKIPPED'
RANK = {PASS: 0, WARN: 1, FAIL: 2}
DEFAULT_PRESET = 'open-bay-driveway-sync'       # the one with every section, so that every option can be used
SECTIONS = {'zone_sync': 'Zone sync', 'open_door': 'Open door', 'climate': 'Climate'}
SEASONS = ('winter', 'summer')

# MADE-UP EXAMPLE VALUES, not measurements.
EQUIPMENT = {'amp_max_ambient_c': 40.0, 'amp_min_operating_c': -10.0, 'amp_topology': 'class_d',
             'enclosure_type': 'ported', 'surround_material': 'rubber', 'dust_class': 'clean',
             'equipment_ip_rating': 'IP20', 'has_fan_or_filter': True, 'ventilation_clearance_cm': 15.0,
             'duty_hours': 4.0}
AIR = {'baseline_temp_c': 20.0, 'baseline_humidity_pct': 50.0, 'pressure_kpa': 101.325, 'distance_m': 3.0}
TUNING = {'room_modes_hz': [28.1, 56.2], 'port_tuning_hz': 32.0}
CLIMATE = {'equipment': EQUIPMENT, 'air': AIR, 'tuning': TUNING}
PRESETS = {
    'closed-garage-mild': {
        'description': 'Door closed on a mild day, garage and kitchen in sync, nothing close to a limit.',
        'zone_sync': {
            'mode': 'music', 'sample_rate_hz': 48000,
            'zones': [{'zone_id': 'garage', 'preset': 'snapcast_local', 'fir_taps': 2049, 'acoustic_distance_m': 3.0},
                      {'zone_id': 'kitchen', 'preset': 'snapcast_local', 'acoustic_distance_m': 2.0}]},
        'climate': {**CLIMATE, 'season': 'winter',
                    'winter': {'ambient_temp_c': 18.0, 'relative_humidity_pct': 50.0, 'equipment_surface_temp_c': 17.0},
                    'summer': {'ambient_temp_c': 26.0, 'relative_humidity_pct': 50.0}}},
    'open-bay-driveway-sync': {
        'description': 'Bay door open, music in the garage and on the driveway, a neighbor behind a fence.',
        'zone_sync': {
            'mode': 'open_doorway', 'sample_rate_hz': 48000,
            'zones': [{'zone_id': 'garage', 'preset': 'snapcast_local', 'fir_taps': 2049, 'acoustic_distance_m': 3.0,
                       'adjacent_to': [{'zone_id': 'driveway', 'doorway_distance_m': 5.0}]},
                      {'zone_id': 'driveway', 'preset': 'snapcast_local', 'acoustic_distance_m': 4.0},
                      {'zone_id': 'kitchen', 'preset': 'snapcast_local', 'acoustic_distance_m': 2.0}],
            'calibration': {'reference_zone': 'garage', 'unit': 'ms', 'measurements': {
                'driveway': [-1.9, -2.1, -2.0, -2.2, -2.0], 'kitchen': [0.8, 1.1, 0.9, 1.0, 1.2]}}},
        'open_door': {
            'coverage': {'length_m': 6.1, 'width_m': 6.1, 'height_m': 2.7, 'door_width_m': 4.9, 'door_height_m': 2.1,
                         'indoor_spl_dba': 80.0, 'driveway_distance_m': 5.0, 'target_driveway_spl_dba': 68.0,
                         'headroom_db': 10.0, 'speaker_orientation': 'facing_outward'},
            'spill': {'neighbor_distance_m': 25.0, 'bass_offset_dbc_minus_dba': 10.0, 'time_of_day': 'daytime',
                      'ordinance_limit_dba': None, 'barrier_height_m': 1.8, 'source_height_m': 1.2,
                      'receiver_height_m': 1.5, 'source_to_barrier_m': 4.0}},
        'climate': {**CLIMATE, 'season': 'summer',
                    'summer': {'ambient_temp_c': 24.0, 'relative_humidity_pct': 55.0}}},
    'winter-condensation-fail': {
        'description': 'Equipment from a cold car in a damp winter garage: its surface is below the frost point. Shown '
                       'because it fails.',
        'zone_sync': {
            'mode': 'music', 'sample_rate_hz': 48000,
            'zones': [{'zone_id': 'garage', 'preset': 'snapcast_local', 'acoustic_distance_m': 3.0},
                      {'zone_id': 'workshop', 'preset': 'spotify_connect', 'acoustic_distance_m': 2.5}]},
        'climate': {**CLIMATE, 'season': 'winter',
                    'winter': {'ambient_temp_c': 1.0, 'relative_humidity_pct': 80.0, 'equipment_surface_temp_c': -6.0},
                    'summer': {'ambient_temp_c': 28.0, 'relative_humidity_pct': 55.0}}},
    'summer-attic-heat-warn': {
        'description': 'Heat from the attic brings the garage close to the highest ambient temperature of the '
                       'amplifier. Shown because it warns.',
        'zone_sync': {
            'mode': 'music', 'sample_rate_hz': 48000,
            'zones': [{'zone_id': 'garage', 'preset': 'snapcast_local', 'acoustic_distance_m': 3.0},
                      {'zone_id': 'loft', 'preset': 'snapcast_local', 'acoustic_distance_m': 1.5}]},
        'climate': {**CLIMATE, 'season': 'summer',
                    'summer': {'ambient_temp_c': 37.0, 'relative_humidity_pct': 35.0},
                    'winter': {'ambient_temp_c': 6.0, 'relative_humidity_pct': 60.0}}},
}

# Numeric options that replace one value of a preset: name of the option -> (part, field, limits, unit, help).
NUMBERS = {
    'length_m': ('coverage', 'length_m', door.ROOM_M, 'm', 'inside length of the garage'),
    'width_m': ('coverage', 'width_m', door.ROOM_M, 'm', 'inside width, along the wall with the door'),
    'height_m': ('coverage', 'height_m', door.ROOM_M, 'm', 'inside height'),
    'door_width_m': ('coverage', 'door_width_m', door.DOOR_M, 'm', 'width of the open door'),
    'door_height_m': ('coverage', 'door_height_m', door.DOOR_M, 'm', 'height of the open door'),
    'indoor_spl_dba': ('coverage', 'indoor_spl_dba', door.SPL_DBA, 'dBA', 'level inside the garage'),
    'driveway_distance_m': ('coverage', 'driveway_distance_m', door.DISTANCE_M, 'm', 'open bay to the listener'),
    'target_driveway_spl_dba': ('coverage', 'target_driveway_spl_dba', door.TARGET_DBA, 'dBA',
                                'level wanted on the driveway'),
    'headroom_db': ('coverage', 'headroom_db', door.HEADROOM_DB, 'dB', 'what amplifier and speakers have left'),
    'neighbor_distance_m': ('spill', 'neighbor_distance_m', door.DISTANCE_M, 'm', 'open bay to the neighbor'),
    'source_spl_dba': ('spill', 'source_spl_dba', door.SPL_DBA, 'dBA',
                       'level measured outside in front of the bay, instead of the one from the coverage'),
    'source_reference_distance_m': ('spill', 'source_reference_distance_m', door.REFERENCE_M, 'm',
                                    'where --source-spl-dba was measured (advisor default: 1 m)'),
    'bass_offset_db': ('spill', 'bass_offset_dbc_minus_dba', door.BASS_OFFSET_DB, 'dB',
                       'how much more the source reads in dBC than in dBA'),
    'ordinance_limit_dba': ('spill', 'ordinance_limit_dba', door.LIMIT_DBA, 'dBA',
                            'local noise limit, instead of the typical one for the time of day'),
    'barrier_height_m': ('spill', 'barrier_height_m', door.BARRIER_M, 'm', 'height of the fence'),
    'source_height_m': ('spill', 'source_height_m', door.HEIGHT_M, 'm', 'height of the speakers'),
    'receiver_height_m': ('spill', 'receiver_height_m', door.HEIGHT_M, 'm', 'height of the ears of the neighbor'),
    'source_to_barrier_m': ('spill', 'source_to_barrier_m', door.DISTANCE_M, 'm', 'open bay to the fence'),
    'ambient_temp_c': ('present', 'ambient_temp_c', climate.TEMPERATURE_C, 'C', 'air in the garage now'),
    'relative_humidity_pct': ('present', 'relative_humidity_pct', climate.HUMIDITY_PCT, '%', 'humidity now'),
    'equipment_surface_temp_c': ('present', 'equipment_surface_temp_c', climate.TEMPERATURE_C, 'C',
                                 'coldest surface of the equipment now'),
    'winter_temp_c': ('winter', 'ambient_temp_c', climate.TEMPERATURE_C, 'C', 'air in the garage in winter'),
    'winter_humidity_pct': ('winter', 'relative_humidity_pct', climate.HUMIDITY_PCT, '%', 'humidity in winter'),
    'summer_temp_c': ('summer', 'ambient_temp_c', climate.TEMPERATURE_C, 'C', 'air in the garage in summer'),
    'summer_humidity_pct': ('summer', 'relative_humidity_pct', climate.HUMIDITY_PCT, '%', 'humidity in summer'),
    'baseline_temp_c': ('air', 'baseline_temp_c', climate.TEMPERATURE_C, 'C', 'air when the system was tuned'),
    'baseline_humidity_pct': ('air', 'baseline_humidity_pct', climate.HUMIDITY_PCT, '%',
                              'humidity when the system was tuned'),
    'pressure_kpa': ('air', 'pressure_kpa', climate.PRESSURE_KPA, 'kPa', 'air pressure'),
    'listening_distance_m': ('air', 'distance_m', climate.DISTANCE_M, 'm', 'path for the treble absorption'),
    'port_tuning_hz': ('tuning', 'port_tuning_hz', climate.FREQUENCY_HZ, 'Hz', 'port tuning at the baseline climate'),
    'amp_max_ambient_c': ('equipment', 'amp_max_ambient_c', climate.AMP_MAX_AMBIENT_C, 'C',
                          'highest ambient temperature of the amplifier'),
    'amp_min_operating_c': ('equipment', 'amp_min_operating_c', climate.AMP_MIN_OPERATING_C, 'C',
                            'lowest operating temperature of the amplifier'),
    'ventilation_clearance_cm': ('equipment', 'ventilation_clearance_cm', climate.CLEARANCE_CM, 'cm',
                                 'free space around the heatsinks'),
    'duty_hours': ('equipment', 'duty_hours', climate.DUTY_HOURS, 'h', 'hours of use a day'),
}
CHOICES = {
    'speaker_orientation': ('coverage', tuple(door.AIM_LOSS_DB), 'where the speakers face'),
    'time_of_day': ('spill', tuple(door.ORDINANCE_DBA), 'picks the typical noise limit'),
    'season': ('climate', SEASONS, 'which season the present climate is'),
    'amp_topology': ('equipment', climate.AMP_TOPOLOGIES, 'class of the amplifier'),
    'enclosure_type': ('equipment', climate.ENCLOSURE_TYPES, 'cabinet of the speakers'),
    'surround_material': ('equipment', tuple(climate.SURROUNDS), 'surround of the woofers'),
    'dust_class': ('equipment', climate.DUST_CLASSES, 'dust in the garage'),
}
BARRIER = ('barrier_height_m', 'source_height_m', 'receiver_height_m', 'source_to_barrier_m')
DOOR_OPTIONS = {*(name for table in (NUMBERS, CHOICES) for name, item in table.items()
                  if item[0] in ('coverage', 'spill')), 'no_barrier'}
ZONE_KEYS = ('zones', 'adjacent_pairs', 'mode', 'sample_rate_hz')
CALIBRATION_KEYS = ('reference_zone', 'measurements', 'unit', 'sample_rate_hz')
JSON_OPTIONS = ('zones_json', 'zones_file', 'calibration_json')

ASSUMPTIONS_NOTE = 'The preset values are made-up examples, not measurements. Replace them with your own.'


class PlanInputError(ValueError):
    """Options that cannot be used, or not together."""


ADVISOR_ERRORS = (sync.ZoneSyncError, door.OpenDoorAdvisorError, climate.EnvironmentAdvisorError, TargetCurveError)


def option(name):
    return '--' + name.replace('_', '-')


# ---- inputs --------------------------------------------------------------------------------------
def known(value, name, keys, required):
    """The entries of a JSON object that are not null; an unknown key is refused."""
    if not isinstance(value, dict):
        raise PlanInputError(f'{option(name)}: must be a JSON object')
    if not set(value) <= set(keys):
        raise PlanInputError(f"{option(name)}: has an unknown key; allowed: {', '.join(keys)}")
    value = {key: item for key, item in value.items() if item is not None}
    for key in required:
        if key not in value:
            raise PlanInputError(f'{option(name)}: must have {key}')
    return value


def parse_json(text, name):
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        raise PlanInputError(f'{option(name)}: not valid JSON') from None


def zone_inputs(preset, given):
    """(arguments of plan_zone_sync, arguments of calibrate_zone_offsets or None, notes)."""
    values, notes = copy.deepcopy(PRESETS[preset]['zone_sync']), []
    calibration = values.pop('calibration', None)
    name = next((name for name in ('zones_json', 'zones_file') if name in given), None)
    if name:
        data = (parse_json(given[name], name) if name == 'zones_json' else
                read_json_file(given[name], option(name), sync.MAX_INPUT_BYTES))
        values.update(known({'zones': data} if isinstance(data, list) else data, name, ZONE_KEYS, ('zones',)))
        if calibration and 'calibration_json' not in given:
            notes.append('The example calibration of the preset is left out, because other zones were given.')
        calibration = None
    if 'calibration_json' in given:
        calibration = known(parse_json(given['calibration_json'], 'calibration_json'), 'calibration_json',
                            CALIBRATION_KEYS, CALIBRATION_KEYS[:2])
    for target in (values, calibration):
        if target is not None and 'sample_rate_hz' in given:
            target['sample_rate_hz'] = given['sample_rate_hz']
    if 'mode' in given:
        values['mode'] = given['mode']
    return values, calibration, notes


def replaced(given, part):
    """The fields of one part of a preset that options replace."""
    return {**{field: given[name] for name, (where, field, *_) in NUMBERS.items() if where == part and name in given},
            **{name: given[name] for name, (where, *_) in CHOICES.items() if where == part and name in given}}


def door_inputs(preset, given):
    """(coverage, spill) as arguments of the advisor, or None without an open door. A level may still be missing."""
    values = copy.deepcopy(PRESETS[preset].get('open_door'))
    if values is None:
        unused = [option(name) for name in given if name in DOOR_OPTIONS]
        if unused:
            raise PlanInputError(f"{', '.join(unused)}: the garage door is closed in the preset {preset}; use "
                                 f'--preset {DEFAULT_PRESET}')
        return None
    if given.get('no_barrier'):
        clash = [option(name) for name in BARRIER if name in given]
        if clash:
            raise PlanInputError(f"--no-barrier: cannot be combined with {', '.join(clash)}")
        values['spill'].update(dict.fromkeys(BARRIER))
    if 'source_reference_distance_m' in given and 'source_spl_dba' not in given:
        raise PlanInputError('--source-reference-distance-m: needs --source-spl-dba, the level measured there')
    return {**values['coverage'], **replaced(given, 'coverage')}, {**values['spill'], **replaced(given, 'spill')}


def climate_inputs(preset, given):
    """{'season': present season, 'seasons': {season: climate}, 'shared': equipment and air, 'tuning': ...}."""
    values = copy.deepcopy(PRESETS[preset]['climate'])
    present = given.get('season', values['season'])
    seasons = {name: {**values.get(name, {}), **replaced(given, name)} for name in SEASONS}
    for name, twin in (('ambient_temp_c', f'{present}_temp_c'), ('relative_humidity_pct', f'{present}_humidity_pct')):
        if name in given and twin in given:
            raise PlanInputError(f'{option(name)}: cannot be combined with {option(twin)}, as the present climate is '
                                 f'that of {present}')
    seasons[present].update(replaced(given, 'present'))
    for name, season in seasons.items():
        if season or name == present:
            for field, short in (('ambient_temp_c', 'temp_c'), ('relative_humidity_pct', 'humidity_pct')):
                if field not in season:
                    raise PlanInputError(f'{option(f"{name}_{short}")}: is needed too, as the preset {preset} has no '
                                         f'{name} climate')
    tuning = {**values['tuning'], **replaced(given, 'tuning')}
    if 'room_modes_hz' in given:
        tuning['room_modes_hz'] = given['room_modes_hz']
    equipment = {**values['equipment'], **replaced(given, 'equipment')}
    equipment.update((name, given[name]) for name in ('equipment_ip_rating', 'has_fan_or_filter') if name in given)
    return {'season': present, 'seasons': {name: season for name, season in seasons.items() if season},
            'air': {**values['air'], **replaced(given, 'air')}, 'equipment': equipment, 'tuning': tuning}


# ---- sections ------------------------------------------------------------------------------------
def worst(statuses):
    return max(statuses, key=RANK.__getitem__)


def finding(part, status, message):
    return {'part': part, 'status': status, 'message': message}


def section(results, audits, findings, advice, notes=(), **more):
    """One section of the report. ``results`` is {part: (status, result of the advisor)}."""
    parts = {name: FAIL if not audits[name]['ok'] else status for name, (status, _) in results.items()}
    broken = [finding(name, FAIL, f'The audit failed: {text}') for name, audit in audits.items() if not audit['ok']
              for text in audit.get('errors') or audit.get('violations') or ['no reason given']]
    return {'status': worst(parts.values()), 'parts': parts, **more,
            **{name: result for name, (_, result) in results.items()}, 'audits': audits,
            'findings': broken + findings, 'recommendations': list(dict.fromkeys(advice)), 'notes': list(notes)}


def zone_section(plan_args, calibration_args, notes):
    plan_args = dict(plan_args)
    reports = {'plan': sync.plan_zone_sync(plan_args.pop('zones'), **plan_args)}
    if calibration_args is not None:
        rate = reports['plan']['sample_rate_hz']
        report = reports['calibration'] = sync.calibrate_zone_offsets(**{'sample_rate_hz': rate, **calibration_args})
        names = {zone['zone_id'] for zone in reports['plan']['zones']}
        if not {zone['zone_id'] for zone in report['zones']} <= names:
            raise PlanInputError('--calibration-json: must name only zones of the plan')
    audits = {name: sync.audit_zone_sync_plan(report) for name, report in reports.items()}
    texts = {name: list(dict.fromkeys([*report['warnings'], *audits[name]['warnings']]))
             for name, report in reports.items()}
    return section({name: (WARN if texts[name] else PASS, report) for name, report in reports.items()}, audits,
                   [finding(name, WARN, text) for name in reports for text in texts[name]], [],
                   [*notes, *(note for report in reports.values() for note in report['notes'])])


def bay_level(coverage_args, coverage):
    """(level in front of the bay, note): what the coverage advisor predicts at its own reference distance."""
    reachable = not coverage['amp_clipping_and_excursion_risk']
    indoor = coverage['indoor_spl_at_target_dba'] if reachable else coverage['inputs']['indoor_spl_dba']
    distance, level = coverage['bay_reference_distance_m'], None
    if indoor <= door.SPL_DBA[1]:
        level = door.evaluate_open_door_coverage(**{**coverage_args, 'indoor_spl_dba': indoor,
                                                    'driveway_distance_m': distance})['predicted_driveway_spl_dba']
    if level is None or level < door.SPL_DBA[0]:
        raise PlanInputError('--source-spl-dba: is needed here, as the level in front of the bay that follows from the '
                             'coverage is outside the range of the advisor')
    return level, (f'The neighbor check uses {level:.1f} dBA at {distance:g} m in front of the bay, from the coverage '
                   + ('at the gain that reaches the driveway target.' if reachable else
                      'at the present gain, because the target is out of reach.'))


def door_section(coverage_args, spill_args):
    coverage, spill_args, notes = door.evaluate_open_door_coverage(**coverage_args), dict(spill_args), []
    if 'source_spl_dba' not in spill_args:
        spill_args['source_spl_dba'], note = bay_level(coverage_args, coverage)
        spill_args['source_reference_distance_m'] = coverage['bay_reference_distance_m']
        notes.append(note)
        if coverage['aim_loss_db'] > 0:
            notes.append('The aim loss of the speakers hardly holds for bass, so the bass at the neighbor may be more '
                         'than estimated. Measure in front of the bay, or raise --bass-offset-db.')
    reports = {'coverage': coverage, 'spill': door.evaluate_driveway_spill(**spill_args)}
    audits = {name: door.audit_open_door_plan({**report['inputs'], 'kind': report['kind']}, report)
              for name, report in reports.items()}
    return section({name: (report['status'].upper(), report) for name, report in reports.items()}, audits,
                   [finding(name, report['status'].upper(), text) for name, report in reports.items()
                    for text in report['warnings']],
                   [text for report in reports.values() for text in report['recommendations']], notes)


def climate_section(inputs):
    present, seasons, shared = inputs['season'], inputs['seasons'], {**inputs['air'], **inputs['equipment']}

    def air(season):
        return climate.compute_air_acoustics({
            **{name: seasons[season][name] for name in ('ambient_temp_c', 'relative_humidity_pct')},
            **inputs['air'], **inputs['tuning']})

    reports = {'air_acoustics': air(present),
               'environment': climate.evaluate_environment({**seasons[present], **shared})}
    if len(seasons) == len(SEASONS):
        first = air(SEASONS[0])         # compare_seasons wants the frequencies of its first season
        reports['seasons'] = climate.compare_seasons({
            **seasons, **shared, 'room_modes_hz': [mode['shifted_hz'] for mode in first['room_modes']],
            'port_tuning_hz': first['port_tuning']['shifted_hz']})
    audits = {name: climate.audit_environment_plan(report) for name, report in reports.items()}
    findings, advice, seen = [], [], set()
    for name, report in reports.items():
        for status, texts in ((FAIL, report['violations']), (WARN, report['warnings'])):
            findings += [finding(name, status, text) for text in texts if text not in seen]
        advice += [text for text in report['recommendations'] if text not in seen]
        # The comparison repeats what was said about the present climate, with its season in front.
        seen.update(f'{present}: {text}' for key in ('violations', 'warnings', 'recommendations')
                    for text in report[key])
    return section({name: (report['status'].upper(), report) for name, report in reports.items()}, audits, findings,
                   advice, present_season=present)


def build_report(preset, given):
    """Everything the report shows, as one dict that can be written as JSON."""
    zones = zone_inputs(preset, given)
    opening = door_inputs(preset, given)
    air = climate_inputs(preset, given)
    sections = {'zone_sync': zone_section(*zones), 'open_door': door_section(*opening) if opening else None,
                'climate': climate_section(air)}
    status = worst(item['status'] for item in sections.values() if item)
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'garage_zone_climate_plan', 'applied': False,
        'live_sound_changed': False, 'preset': preset, 'preset_description': PRESETS[preset]['description'],
        'illustrative_assumptions': True, 'status': status, 'exit_code': int(status == FAIL),
        'section_status': {name: item['status'] if item else SKIPPED for name, item in sections.items()},
        'audits_ok': all(audit['ok'] for item in sections.values() if item for audit in item['audits'].values()),
        # A path or a whole zone list does not belong here.
        'overrides': {name: '(given)' if name in JSON_OPTIONS else value for name, value in given.items()},
        **sections,
        'findings': [{'section': name, **entry} for name, item in sections.items() if item
                     for entry in item['findings']],
        'recommendations': [f'{SECTIONS[name]}: {text}' for name, item in sections.items() if item
                            for text in item['recommendations']],
        'notes': [ASSUMPTIONS_NOTE, *(note for item in sections.values() if item for note in item['notes'])],
        'safety_notes': [sync.SAFETY_RULE, *([door.SAFETY_NOTE] if opening else []), climate.SAFETY_NOTE]}


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='', rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_long_words=False, break_on_hyphens=False)


def _rows(rows):
    return [line for label, value in rows for line in _wrap(value, f'  {label:<27}', ' ' * 29)]


def _zone_lines(data):
    plan, calibration = data['plan'], data.get('calibration')
    width = max(len('Zone'), *(len(zone['zone_id']) for zone in plan['zones']))
    lines = [f"  {'Zone':<{width}}{'Latency':>13}{'Delay':>12}{'Samples':>10}"]
    lines += [f"  {zone['zone_id']:<{width}}{zone['total_latency_ms']:>10.2f} ms"
              f"{zone['compensation_delay_ms']:>9.2f} ms{zone['compensation_samples']:>10}"
              + ('  slowest' if zone['is_anchor'] else '')
              for zone in plan['zones']]
    lines += _rows([('Mode', plan['mode']),
                    ('Group latency', f"{plan['anchor_latency_ms']:.2f} ms, the mode warns above "
                                      f"{plan['group_latency_limit_ms']:g} ms"),
                    *(('Doorway', f"{bleed['zone_a']} - {bleed['zone_b']}, {bleed['doorway_distance_m']:g} m: sound "
                                  f"arrives {bleed['arrival_mismatch_ms']:.2f} ms apart")
                      for bleed in plan['bleed_assessments'])])
    if calibration:
        lines.append(f"  Measured against {calibration['reference_zone']}, delays on top of the active ones:")
        lines += [f"    {zone['zone_id']:<{width}}  offset {zone['median_offset_ms']:+.2f} ms, delay "
                  f"{zone['compensation_delay_ms']:.2f} ms, confidence {zone['confidence']}"
                  for zone in calibration['zones']]
    return lines


def _door_lines(data):
    coverage, spill = data['coverage'], data['spill']
    limit, cuts = spill['compliance'], spill['dsp_cuts']
    high_pass = cuts['high_pass_hz']
    return _rows([
        ('Driveway level', f"{coverage['predicted_driveway_spl_dba']:.1f} dBA at "
                           f"{coverage['inputs']['driveway_distance_m']:g} m, target "
                           f"{coverage['inputs']['target_driveway_spl_dba']:g} dBA"),
        ('Gain for the target', f"{coverage['required_gain_db']:.1f} dB, headroom margin "
                                f"{coverage['headroom_margin_db']:.1f} dB (do not apply it as it is)"),
        ('Open-door bass loss', f"{coverage['bass_boundary_loss_db']:.1f} dB below "
                                f"{coverage['bass_loss_below_hz']:g} Hz"),
        ('Neighbor level', f"{spill['neighbor_spl_dba']:.1f} dBA and {spill['neighbor_low_frequency_spl_dbc']:.1f} dBC "
                           f"at {spill['inputs']['neighbor_distance_m']:g} m"),
        ('Noise limit', f"{limit['limit_dba']:g} dBA ({limit['limit_source']}), margin {limit['margin_db']:.1f} dB"),
        ('Cuts for the neighbor', f"master {cuts['master_trim_db']:.1f} dB, sub {cuts['sub_trim_db']:.1f} dB, "
                                  'high-pass ' + ('none' if high_pass is None else f'{high_pass:g} Hz'))])


def _climate_lines(data):
    air, report, seasons = data['air_acoustics'], data['environment'], data.get('seasons')
    inputs, frost = report['inputs'], report['frost_point_c']
    surface = inputs['equipment_surface_temp_c']
    rows = [('Present climate', f"{data['present_season']}, {inputs['ambient_temp_c']:g} C, "
                                f"{inputs['relative_humidity_pct']:g} % humidity, equipment surface "
                                + ('not measured' if surface is None else f'{surface:g} C')),
            ('Power on allowed', 'yes' if report['power_on_allowed'] else 'NO'),
            ('Dew point', f"{report['dew_point_c']:.1f} C"
                          + ('' if frost is None else f', frost point {frost:.1f} C')),
            ('Dew point margin', f"{report['dew_point_margin_c']:.1f} C"),
            ('Recommended trim', f"{report['recommended_trim_db']:g} dB, warm-up {report['warm_up_minutes']:g} min"),
            ('Speed of sound', f"{air['current']['speed_of_sound_mps']:.1f} m/s, "
                               f"{air['speed_of_sound_shift_pct']:+.2f} % from the baseline"),
            ('Room modes', ', '.join(f"{mode['reference_hz']:g} -> {mode['shifted_hz']:.1f} Hz"
                                     for mode in air['room_modes'])),
            ('Port tuning', f"{air['port_tuning']['reference_hz']:g} -> {air['port_tuning']['shifted_hz']:.1f} Hz")]
    if seasons:
        rows += [(name.capitalize(), f"{item['status'].upper()}, dew point margin {item['dew_point_margin_c']:.1f} C, "
                                     f"trim {item['recommended_trim_db']:g} dB")
                 for name, item in seasons['seasons'].items()]
        rows.append(('Winter to summer', f"speed of sound {seasons['speed_of_sound_shift_pct']:+.2f} %"))
    return _rows(rows)


def render_text(data):
    lines = ['Garage zone, open door and climate plan', '', f"Preset: {data['preset']}",
             *_wrap(data['preset_description'], '  '), *_wrap(f'MADE-UP EXAMPLE VALUES: {ASSUMPTIONS_NOTE}', '  ')]
    if data['overrides']:
        lines.append('Overrides:')
        for name, value in data['overrides'].items():
            lines.append(f"  {name} = {f'{value:g}' if type(value) is float else value}")
    lines += ['', f"OVERALL STATUS: {data['status']}"]
    for name, render in (('zone_sync', _zone_lines), ('open_door', _door_lines), ('climate', _climate_lines)):
        item = data[name]
        lines += ['', f"{SECTIONS[name]}: {data['section_status'][name]}"]
        if item is None:
            lines.append('  The garage door is closed in this preset, so nothing was checked here.')
            continue
        lines += render(item) + _rows([
            ('Parts', ', '.join(f'{part} {status}' for part, status in item['parts'].items())),
            ('Audits', ', '.join(f"{part} {'ok' if audit['ok'] else 'FAILED'}"
                                 for part, audit in item['audits'].items()))])
    findings = [f"{item['status']}  {SECTIONS[item['section']]}, {item['part']}: {item['message']}"
                for item in data['findings']]
    for title, texts in (('Findings (with the status of the part)', findings),
                         ('Recommendations', data['recommendations']),
                         ('Notes', [*data['notes'], *data['safety_notes']])):
        lines += ['', f'{title}:']
        for text in texts or ['none']:
            lines += _wrap(text, '  - ', '    ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def number(limits, unit=''):
    """An argparse type: a finite decimal number within ``limits``. Refuses NaN and infinities."""
    def parse(text):
        if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
        value = float(text)
        if not limits[0] <= value <= limits[1]:     # also 1e999, which is an infinity
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not from {limits[0]:.10g} to {limits[1]:.10g} {unit}')
        return value + 0.0                          # no -0.0
    return parse


def frequencies(text):
    """An argparse type: frequencies with commas."""
    parse, items = number(climate.FREQUENCY_HZ, 'Hz'), text.split(',')
    if len(items) > climate.MAX_MODES:
        raise argparse.ArgumentTypeError(f'has more than {climate.MAX_MODES} frequencies')
    return [parse(item.strip()) for item in items]


def ip_rating(text):
    """The advisor judges it; it takes two digits without the IP only as a number."""
    return int(text) if re.fullmatch('[0-9]{2}', text) else text


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        self.exit(2, 'error: ' + ' '.join(message.split()) + '\n')


def build_parser():
    presets = '\n'.join(textwrap.fill(f"{name}: {preset['description']}", WIDTH, initial_indent='  ',
                                      subsequent_indent='      ', break_on_hyphens=False)
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description='Plan garage audio over several zones: playback sync, an open garage door, and the climate.\n'
                    'Read-only: plays no sound, writes no file and applies nothing.',
        epilog=f'presets (made-up example values, not measurements):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET,
                        help='the starting values (default: %(default)s)')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and exit')
    parser.add_argument('--json', action='store_true', help='print JSON with all advisor results and audits')

    group = parser.add_argument_group('zone sync')
    group.add_argument('--mode', choices=sync.SYNC_MODES, help='what the zones are used for')
    low, high = sync.SAMPLE_RATE_HZ
    group.add_argument('--sample-rate-hz', type=number((low, high), 'Hz'), metavar='HZ',
                       help=f'of the zones that do not state their own, {low} to {high} Hz')
    source = group.add_mutually_exclusive_group()
    source.add_argument('--zones-json', metavar='JSON',
                        help='other zones: a list, or an object with zones and optionally adjacent_pairs, mode and '
                             'sample_rate_hz; the fields and transport presets are in garage_audio/zone_sync.py')
    source.add_argument('--zones-file', metavar='PATH', help='the same from a file')
    group.add_argument('--calibration-json', metavar='JSON',
                       help='measured offsets: an object with reference_zone and measurements, such as '
                            '{"reference_zone":"garage","measurements":{"kitchen":[1.2,1.1,1.3]}}')

    groups = {'coverage': parser.add_argument_group('open door: level on the driveway'),
              'spill': parser.add_argument_group('open door: level at the neighbor',
                                                 'a fence needs its height and the three sizes that follow it'),
              'climate': parser.add_argument_group('climate'), 'equipment': parser.add_argument_group('equipment')}
    for name, (part, _, limits, unit, text) in NUMBERS.items():
        groups.get(part, groups['climate']).add_argument(
            option(name), type=number(limits, unit), metavar=unit.upper(),
            help=f'{text}, {limits[0]:g} to {limits[1]:g} {unit}'.replace('%', '%%'))
    for name, (part, choices, text) in CHOICES.items():
        groups[part].add_argument(option(name), choices=choices, help=text)
    groups['spill'].add_argument('--no-barrier', action='store_const', const=True, help='there is no fence')
    groups['climate'].add_argument('--room-modes-hz', type=frequencies, metavar='HZ[,HZ...]',
                                   help='room modes at the baseline climate, with commas')
    groups['equipment'].add_argument('--equipment-ip-rating', type=ip_rating, metavar='IPXX',
                                     help='such as IP20 or IP5X')
    groups['equipment'].add_argument('--has-fan-or-filter', action=argparse.BooleanOptionalAction,
                                     help='whether the equipment has a fan or a filter')
    return parser


def list_presets(as_json):
    if as_json:
        return json.dumps({'illustrative_assumptions': True, 'default': DEFAULT_PRESET, 'presets': PRESETS}, indent=2,
                          allow_nan=False)
    return '\n'.join(['Made-up example values, not measurements:',
                      *(f"{name}: {preset['description']}" for name, preset in PRESETS.items())])


def show(text):
    """Print it even where the terminal cannot show every character of a zone name."""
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
    except (PlanInputError, *ADVISOR_ERRORS) as error:
        parser.error(str(error))
    show(json.dumps(data, indent=2, allow_nan=False) if as_json else render_text(data))
    return data['exit_code']


if __name__ == '__main__':
    sys.exit(main())
