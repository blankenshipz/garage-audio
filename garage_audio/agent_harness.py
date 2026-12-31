"""Private conversations of the on-platform agent, and the runs that extend them (stdlib only).

One JSON file per conversation. ``agent.run`` saves the user message, runs ``agent_runtime``
without holding any lock, then saves the tool calls and the reply. One run per conversation.
"""
from __future__ import annotations

import contextlib
import copy
import datetime
import json
import os
import re
import stat
import threading
import time
import uuid
from pathlib import Path

from . import acoustic_history, agent_guard, agent_runtime, amp_matching, audit_report, bom_advisor, cabling_advisor
from . import coverage_advisor, crossover_advisor, dsp_linter, enclosure_advisor, environment_advisor, fleet_profiles
from . import gain_staging, imaging_advisor, listening_scenes, listening_test_advisor, loudness_planner
from . import maintenance_advisor, measurement_qa, multisub_optimizer
from . import noise_floor_advisor, phase_advisor, playback_schedules, power_grounding_advisor, private_records
from . import profile_bundles, profile_diff_advisor, rack_thermal_advisor
from . import room_acoustics, room_decay, source_routing, target_curves
from . import treatment_planner, zone_sync
from .agent_runtime import MAX_TIMEOUT, MAX_TURNS, PROVIDERS, AgentFailure, Cancelled
from .capability_registry import CapabilityError
from .ops_mcp.bundles import SAFETY_CODES
from .ops_mcp.errors import OpsError
from .ops_mcp.schema import validate

MAX_BYTES = 4 * 1024 * 1024
MAX_SESSIONS = 128
MAX_ITEMS = 512
# A new message is refused above these, so one more run always fits in the record.
FULL_BYTES, FULL_ITEMS = 1024 * 1024, MAX_ITEMS - 128
MAX_RUN_HISTORY = 50
MAX_ACTIVE_RUNS = 4
_MAINTENANCE_FIELDS = ['days_since_amp_dust_clean', 'days_since_terminal_check', 'days_since_gfci_test',
                       'days_since_baseline_sweep', 'days_since_config_backup', 'environment_class']
_RACK_PLACE_FIELDS = ['ambient_c', 'ambient_f', 'cabinet_width_mm', 'cabinet_height_mm', 'cabinet_depth_mm',
                      'cabinet_volume_l', 'cabinet_surface_m2', 'cabinet_material']
_CLIMATE_FIELDS = ['ambient_temp_c', 'relative_humidity_pct']
_AIR_FIELDS = ['baseline_temp_c', 'baseline_humidity_pct', 'pressure_kpa', 'distance_m']
_TUNING_FIELDS = ['room_modes_hz', 'port_tuning_hz']
_EQUIPMENT_FIELDS = ['amp_max_ambient_c', 'amp_min_operating_c', 'amp_topology', 'enclosure_type', 'surround_material',
                     'dust_class', 'equipment_ip_rating', 'has_fan_or_filter', 'ventilation_clearance_cm', 'duty_hours']
SCHEMAS = {
    'agent.status': ([], []),
    'agent.context': ([], []),
    'agent.session.list': ([], []),
    'agent.config.get': ([], []),
    'agent.config.set': (['provider', 'model', 'credential_ref', 'max_turns', 'timeout_seconds'], []),
    'agent.session.create': ([], ['name', 'room_id']),
    'agent.session.get': (['id'], []),
    'agent.session.rename': (['id', 'expected_version', 'title'], []),
    'agent.session.clear': (['id', 'expected_version'], []),
    'agent.session.delete': (['id', 'expected_version'], []),
    'agent.session.export': (['id'], []),
    'agent.run': (['id', 'expected_version', 'message'], ['timeline']),
    'agent.cancel': (['id', 'expected_version'], []),
    'acoustic.history': ([], ['limit', 'tag', 'include_bands']),
    'acoustic.record': (['label', 'bands'], ['tags', 'notes', 'source', 'topology', 'active_scene', 'dsp_summary',
                                             'metrics', 'recorded_at', 'pin_as_reference']),
    'acoustic.compare': (['before_id', 'after_id'], []),
    'acoustic.pin_reference': (['snapshot_id'], []),
    'acoustic.drift': ([], ['snapshot_id', 'reference_id', 'thresholds']),
    'fleet.targets': ([], ['tag']),
    'fleet.upsert_target': (['target'], []),
    'fleet.delete_target': (['target_id'], []),
    'fleet.plan_sync': (['bundle'], ['target_ids']),
    'fleet.history': ([], ['target_id', 'limit']),
    'fleet.record_sync': (['target_id', 'bundle_digest', 'backup_id', 'status'], ['mode', 'bundle_name', 'notes']),
    'routing.list': ([], []),
    'routing.get': ([], ['rule_id', 'id']),
    'routing.upsert': (['rule'], []),
    'routing.delete': ([], ['rule_id', 'id']),
    'routing.simulate': (['source'], ['timestamp', 'day', 'time', 'merge_safety_caps']),
    'routing.templates': ([], []),
    'routing.apply_template': (['template_id'], ['overrides', 'replace']),
    'routing.conflicts': ([], []),        # the name the dashboard looks for
    'routing.check_conflicts': ([], []),  # the same operation
    'target.list': ([], []),
    'target.get': ([], ['curve_id', 'id']),
    'target.upsert': (['curve'], []),
    'target.delete': ([], ['curve_id', 'id']),
    'target.synthesize': (['measurement'], ['target_curve', 'target_id', 'max_bands', 'min_freq_hz', 'max_freq_hz',
                                            'max_cut_db', 'min_peak_db', 'q_range', 'sample_rate_hz',
                                            'reference_level_db', 'tweeter_floor_hz']),
    'audit.generate': ([], ['include_markdown']),
    'audit.export': ([], ['format', 'filename', 'overwrite']),
    'crossover.topologies': ([], []),
    'crossover.design': (['topology'], ['main_driver', 'tweeter_driver', 'sub_driver', 'requested_main_sub_hz',
                                        'requested_tweeter_hz', 'slope', 'sample_rate_hz', 'main_distance_m',
                                        'sub_distance_m', 'speed_of_sound_mps', 'measured_phase_diff_deg']),
    'crossover.audit': (['plan'], []),
    'room.modes': (['length_m', 'width_m', 'height_m'], [
        'max_freq_hz', 'rt60_s', 'speed_of_sound_mps', 'include_placement', 'front_wall_m', 'side_wall_m',
        'listener_from_front_m', 'sub_count']),
    'room.sbir': (['front_wall_m'], ['side_wall_m', 'floor_m', 'ceiling_m', 'speed_of_sound_mps']),
    'room.classify': (['measurement'], [
        'length_m', 'width_m', 'height_m', 'max_freq_hz', 'rt60_s', 'front_wall_m', 'side_wall_m', 'floor_m',
        'ceiling_m', 'speed_of_sound_mps', 'peak_threshold_db', 'dip_threshold_db']),
    'decay.analyze': ([], ['samples', 'sample_rate_hz', 'bands', 'broadband', 'length_m', 'width_m', 'height_m',
                           'surface', 'room_type']),
    'decay.compare': (['before', 'after'], ['room_type']),
    'decay.treatment': ([], ['profile', 'samples', 'sample_rate_hz', 'bands', 'broadband', 'length_m', 'width_m',
                             'height_m', 'surface', 'room_type']),
    'schedule.list': ([], ['now', 'timezone']),
    'schedule.upsert': (['id', 'name', 'days', 'start_hhmm', 'end_hhmm'], ['enabled', 'max_volume_pct', 'scene_id',
                                                                           'action']),
    'schedule.delete': (['id'], []),
    'schedule.evaluate': ([], ['now', 'timezone']),
    'sleep_timer.set': (['duration_minutes'], ['action', 'reason', 'now']),
    'sleep_timer.status': ([], ['now']),
    'sleep_timer.clear': ([], []),
    'bundle.export': ([], ['name', 'bundle_name']),
    'bundle.inspect': (['bundle'], []),
    'bundle.diff': (['bundle'], []),
    'bundle.import': (['bundle'], ['mode']),
    'multisub.optimize': ([], ['responses', 'preset', 'dimensions_m', 'subs_m', 'seats_m', 'rt60_s', 'max_peq',
                               'ported_tuning_hz', 'sample_rate_hz']),
    'multisub.simulate': ([], ['responses', 'preset', 'dimensions_m', 'subs_m', 'seats_m', 'rt60_s', 'alignment',
                               'shared_peq', 'sample_rate_hz']),
    'multisub.audit': (['plan'], ['ported_tuning_hz']),
    'loudness.contour': (['listening_spl_db'], [name for name in loudness_planner.CONTOUR_FIELDS
                                                if name != 'listening_spl_db']),
    'loudness.budget': ([], list(loudness_planner.BUDGET_FIELDS)),
    'loudness.plan': ([], ['preset', *loudness_planner.CONTOUR_FIELDS, *loudness_planner.BUDGET_FIELDS]),
    'sync.plan': (['zones'], ['mode', 'adjacent_pairs', 'sample_rate_hz']),
    'sync.calibrate': (['reference_zone', 'measurements'], ['unit', 'sample_rate_hz']),
    'sync.audit': (['plan'], []),
    'gain_staging.analyze': ([], ['dac_preset', 'dac_max_vrms', 'dac_max_dbu', 'dac_dynamic_range_db',
                                  'digital_trim_db', 'limiter_ceiling_db', 'analog_pad_db',
                                  'amp_input_sensitivity_vrms', 'amp_gain_db', 'speaker_sensitivity_db_1w1m',
                                  'speaker_impedance_ohm', 'distance_m']),
    'gain_staging.matrix': ([], ['topology', 'dac_channels', 'channel_map', 'channel_trims_db', 'index_base',
                                 'multi_zone_count', 'tweeter_hpf_hz']),
    'gain_staging.audit': (['plan'], []),
    'mic_check.calibration': ([], ['calibration_text', 'points', 'expected_orientation']),
    'mic_check.sweep': (['sweep'], []),
    'mic_check.session': (['sweeps'], ['calibration_text', 'calibration_report']),
    'amp_match.evaluate': (['amplifier', 'speakers'], [name for name in amp_matching.PLAN_FIELDS
                                                       if name not in ('amplifier', 'speakers')]),
    'amp_match.cable_loss': (['awg', 'length'], [
        'length_unit', 'conductor_material', 'load_impedance_ohm', 'load_min_impedance_ohm', 'load_max_impedance_ohm',
        'amp_damping_factor', 'damping_reference_ohm', 'amp_output_impedance_ohm', 'target_loss_db',
        'target_resistance_pct']),
    'amp_match.audit': (['plan'], []),
    'treatment.porous': (['thickness_mm'], ['flow_resistivity_pa_s_m2', 'preset', 'air_gap_mm', 'frequencies_hz']),
    'treatment.plan': (['room_dimensions_m'], [name for name in treatment_planner.PLAN_FIELDS
                                               if name != 'room_dimensions_m']),
    'treatment.audit': (['plan'], []),
    **{f'dsp_lint.{name}': (configs, ['sample_rate_hz', 'speaker_mode', 'tweeter_channels', 'tweeter_hpf_floor_hz',
                                      'ported_sub_channels', 'port_tuning_hz', 'max_gain_db'])
       for name, configs in (('check', ['config']), ('diff', ['before_config', 'after_config']))},
    'dsp_lint.chain_response': (['config'], ['sample_rate_hz', 'frequencies_hz']),
    'coverage.evaluate': (list(coverage_advisor.EVALUATE_FIELDS), []),
    'coverage.coverage_map': (['room', 'speakers'], [name for name in coverage_advisor.MAP_FIELDS
                                                     if name not in ('room', 'speakers')]),
    'coverage.audit_plan': (['plan'], []),
    'imaging.early_reflections': (['room', 'speakers', 'listener'], ['workbench_height_m', 'absorption',
                                                                     'speed_of_sound_mps']),
    'imaging.stereo_symmetry': (['room', 'speakers', 'listener'], ['absorption', 'speed_of_sound_mps']),
    'imaging.audit_plan': (['plan'], []),
    'phase.polarity_summation': (['pair'], [name for name in phase_advisor.SUM_FIELDS if name != 'pair']),
    'phase.group_delay': ([], list(phase_advisor.DELAY_FIELDS)),
    'phase.audit_plan': (['plan'], []),
    **dict.fromkeys(('profile_diff.diff', 'profile_diff.migration_plan'),
                    (['before', 'after'], ['max_safe_ceiling_dbfs', 'notes'])),
    'profile_diff.audit': (['inputs', 'result'], []),
    'power.circuit_budget': (['loads'], [name for name in power_grounding_advisor.BUDGET_FIELDS if name != 'loads']),
    'power.ground_loop': (['interconnect'], [name for name in power_grounding_advisor.GROUND_LOOP_FIELDS
                                             if name != 'interconnect']),
    'power.audit_plan': (['plan'], []),
    'noise_floor.evaluate': ([], ['preset', 'octave_bands_db', 'ambient_dba', 'ambient_dbc', 'target_listening_dba',
                                  'session_minutes', 'safe_ceiling_dba']),
    'noise_floor.session_exposure': (['segments'], ['target_spl_dba', 'hearing_protection_nrr']),
    'noise_floor.audit_plan': (['plan'], []),
    'enclosure.design': ([], list(enclosure_advisor.PLAN_FIELDS)),
    'enclosure.compare': (['candidates'], ['goal']),
    'enclosure.audit_plan': (['plan'], []),
    'bom.validate_signal_chain': (['topology', 'dac', 'amps', 'speakers'], ['cables', 'bringup_accessories',
                                                                            'distance_m', 'f_protect_hz']),
    'bom.evaluate_budget': (['items', 'budget_usd', 'topology'], ['measurement_mic', 'tweeter_protection_cap']),
    'bom.audit_plan': (['plan'], []),
    'listening_test.level_match': (['configs'], ['tolerance_db', 'max_cut_db']),
    'listening_test.plan': ([], ['test_type', 'trials', 'alpha', 'target_power', 'expected_accuracy', 'seed',
                                 'listening_spl_dba', 'clip_seconds', 'rest_seconds', 'configs']),
    'listening_test.evaluate': (['trials'], ['test_type', 'correct', 'prefer_a', 'prefer_b', 'alpha']),
    'listening_test.audit': (['plan'], []),
    'maintenance.evaluate_drift': (['baseline', 'current'], []),
    'maintenance.plan_schedule': ([], _MAINTENANCE_FIELDS),
    'maintenance.audit_plan': (['plan'], []),
    'rack_thermal.evaluate_heat_load': (['devices'], _RACK_PLACE_FIELDS),
    'rack_thermal.plan_ventilation': ([], ['devices', 'total_heat_w', *_RACK_PLACE_FIELDS, 'target_max_internal_c',
                                           'dust_filter_class', 'intake_exhaust_layout', 'vent_area_cm2', 'fan_cfm',
                                           'fan_count', 'fan_dba_at_1m']),
    'rack_thermal.audit_plan': (['plan'], []),
    'environment.compute_air_acoustics': (_CLIMATE_FIELDS, [*_AIR_FIELDS, *_TUNING_FIELDS]),
    'environment.evaluate': (_CLIMATE_FIELDS, [*_AIR_FIELDS, 'equipment_surface_temp_c', *_EQUIPMENT_FIELDS]),
    'environment.compare_seasons': ([], ['winter', 'summer', 'baseline', 'current', *_AIR_FIELDS, *_TUNING_FIELDS,
                                         *_EQUIPMENT_FIELDS]),
    'environment.audit_plan': (['plan'], []),
    'cabling.evaluate_speaker_run': (['awg', 'nominal_impedance_ohm'],
                                     ['conductor', 'length_m', 'length_ft', 'min_impedance_ohm', 'amp_damping_factor',
                                      'continuous_power_w', 'routing', 'jacket_rating']),
    'cabling.evaluate_interconnect_run': (['topology', 'source_impedance_ohm', 'capacitance_pf_per_m',
                                           'parallel_ac_exposure'], ['length_m', 'length_ft', 'load_impedance_ohm']),
    'cabling.audit_plan': (['plan'], []),
}
_ID = {'type': 'string', 'pattern': '^[a-f0-9]{32}$'}
_TYPES = {'id': _ID, 'room_id': _ID,
          'expected_version': {'type': 'integer', 'minimum': 1},
          'name': {'type': 'string', 'minLength': 1, 'maxLength': 120},
          'title': {'type': 'string', 'minLength': 1, 'maxLength': 120},
          'message': {'type': 'string', 'minLength': 1, 'maxLength': 8000},
          'timeline': {'type': 'boolean'},
          'provider': {'type': 'string', 'enum': list(PROVIDERS)},
          'model': {'type': 'string', 'pattern': f'^{agent_runtime.MODEL_PATTERN}$'},
          'credential_ref': {'type': 'string', 'enum': ['application-agent']},
          'max_turns': {'type': 'integer', 'minimum': 1, 'maximum': MAX_TURNS},
          'timeout_seconds': {'type': 'integer', 'minimum': 1, 'maximum': MAX_TIMEOUT}}


def _object(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}


def _string(high, low=1):
    return {'type': 'string', 'minLength': low, 'maxLength': high}


_DB = {'minimum': -acoustic_history.MAX_ABS_DB, 'maximum': acoustic_history.MAX_ABS_DB}
_HZ = {'exclusiveMinimum': 0, 'maximum': acoustic_history.MAX_FREQ_HZ}
_METRIC_BOUNDS = {'spread_db': {'minimum': 0, 'maximum': 2 * acoustic_history.MAX_ABS_DB},
                  'variance_db2': {'minimum': 0, 'maximum': acoustic_history.MAX_ABS_DB ** 2},
                  'worst_peak_hz': _HZ, 'worst_dip_hz': _HZ}
_TYPES.update({
    **dict.fromkeys(('before_id', 'after_id', 'snapshot_id', 'reference_id'), _ID),
    'limit': {'type': 'integer', 'minimum': 1, 'maximum': acoustic_history.DEFAULT_MAX_SNAPSHOTS},
    'tag': _string(acoustic_history.MAX_TAG_CHARS),
    'include_bands': {'type': 'boolean'},
    'label': _string(acoustic_history.MAX_LABEL_CHARS),
    'bands': {'type': 'array', 'minItems': 1, 'maxItems': acoustic_history.MAX_BANDS,
              'items': _object({'freq_hz': {'type': 'number', **_HZ}, 'db': {'type': 'number', **_DB}},
                               ['freq_hz', 'db'])},
    'tags': {'type': 'array', 'maxItems': acoustic_history.MAX_TAGS,
             'items': _string(acoustic_history.MAX_TAG_CHARS)},
    'notes': _string(acoustic_history.MAX_NOTES_CHARS, 0),
    'source': _string(acoustic_history.MAX_FIELD_CHARS),
    'topology': _string(acoustic_history.MAX_FIELD_CHARS),
    'active_scene': {**_string(acoustic_history.MAX_SCENE_CHARS), 'type': ['string', 'null']},
    'dsp_summary': {'type': ['object', 'null'], 'maxProperties': 64},
    'metrics': _object({name: {'type': ['number', 'null'], **_METRIC_BOUNDS.get(name, _DB)}
                        for name in acoustic_history.METRICS}),
    'recorded_at': _string(40),
    'pin_as_reference': {'type': 'boolean'},
    'thresholds': _object({name: {'type': 'number', 'exclusiveMinimum': 0, 'maximum': acoustic_history.MAX_ABS_DB}
                           for name in acoustic_history.DEFAULT_THRESHOLDS}),
})
_TARGET_ID = {'type': 'string', 'pattern': f'^{fleet_profiles.TARGET_ID_PATTERN}$'}
_DIGEST = {'type': 'string', 'pattern': f'^{fleet_profiles.DIGEST_PATTERN}$'}
_TYPES.update({
    'target_id': _TARGET_ID,
    'target_ids': {'type': 'array', 'minItems': 1, 'maxItems': fleet_profiles.MAX_TARGETS, 'uniqueItems': True,
                   'items': _TARGET_ID},
    'target': _object({
        'target_id': _TARGET_ID,
        'name': _string(fleet_profiles.MAX_NAME_CHARS),
        'topology': {'type': 'string', 'enum': list(fleet_profiles.TOPOLOGIES)},
        'has_subwoofer': {'type': 'boolean'},
        'tweeter_hpf_floor_hz': {'type': ['number', 'null'], 'minimum': fleet_profiles.TWEETER_FLOOR_HZ[0],
                                 'maximum': fleet_profiles.TWEETER_FLOOR_HZ[1]},
        'tags': {'type': 'array', 'maxItems': fleet_profiles.MAX_TAGS,
                 'items': _string(fleet_profiles.MAX_TAG_CHARS)},
        'notes': _string(fleet_profiles.MAX_NOTES_CHARS, 0),
        'current_bundle_digest': {**_DIGEST, 'type': ['string', 'null']},
        'last_drift_status': {'type': ['string', 'null'], 'enum': [*fleet_profiles.DRIFT_STATUSES, None]},
    }, ['target_id']),
    'bundle': {'type': 'object'},  # profile_bundles.validate_bundle reports what is wrong with it
    'bundle_digest': _DIGEST,
    'bundle_name': _string(fleet_profiles.profile_bundles.MAX_NAME),
    'backup_id': {'type': ['string', 'null'], 'maxLength': 64},  # the format is checked by fleet_profiles
    'status': {'type': 'string', 'enum': list(fleet_profiles.SYNC_STATUSES)},
    'mode': {'type': 'string', 'enum': list(fleet_profiles.SYNC_MODES)},
})


def _bounded(kind, limits):
    return {'type': kind, 'minimum': limits[0], 'maximum': limits[1]}


def _nullable(schema):
    return {**schema, 'type': [schema['type'], 'null']}


def _slug(pattern):
    return {'type': 'string', 'pattern': f'^{pattern.pattern}$'}


# The bounds come from the modules that enforce them, which check every value once more.
_RULE_ID, _HHMM = _slug(source_routing.RULE_ID), _slug(source_routing.HHMM)
_SOURCE = {'type': 'string', 'enum': list(source_routing.CANONICAL_SOURCES)}
_DAY = {'type': 'string', 'enum': list(source_routing.DAYS)}
_WINDOW = {'start_hhmm': _HHMM, 'end_hhmm': _HHMM,
           'days': _nullable({'type': 'array', 'minItems': 1, 'maxItems': len(source_routing.DAYS), 'items': _DAY})}
_RULE = {
    'id': _RULE_ID,
    'name': _string(source_routing.MAX_NAME),
    'enabled': {'type': 'boolean'},
    'priority': _bounded('integer', source_routing.PRIORITY),
    'source': _SOURCE,
    'window': _nullable(_object(_WINDOW, ['start_hhmm', 'end_hhmm'])),
    'actions': _object({name: _nullable(schema) for name, schema in {
        'scene_id': _slug(source_routing.SCENE_ID),
        'max_volume_pct': _bounded('integer', source_routing.VOLUME_PCT),
        'default_volume_pct': _bounded('integer', source_routing.VOLUME_PCT),
        'max_play_minutes': _bounded('integer', source_routing.PLAY_MINUTES),
        'cut_only_trim_db': _bounded('number', source_routing.TRIM_DB),
        'notes': _string(source_routing.MAX_NOTES)}.items()}),
}
_CURVE_ID = _slug(target_curves.CURVE_ID)
_CURVE = _object({
    'id': _CURVE_ID,
    'name': _string(target_curves.MAX_NAME),
    'description': _string(target_curves.MAX_DESCRIPTION, 0),
    'points': {'type': 'array', 'minItems': 2, 'maxItems': target_curves.MAX_POINTS,
               'items': _object({'freq_hz': _bounded('number', target_curves.FREQ_HZ),
                                 'db': _bounded('number', target_curves.TARGET_DB)}, ['freq_hz', 'db'])},
}, ['id', 'name', 'points'])
_LEVEL = _bounded('number', (-target_curves.MAX_LEVEL_DB, target_curves.MAX_LEVEL_DB))
_MEASURED_HZ = {'type': 'number', 'exclusiveMinimum': 0, 'maximum': target_curves.MAX_MEASURED_HZ}


def _measured(items):
    return {'type': 'array', 'minItems': 3, 'maxItems': target_curves.MAX_MEASUREMENT_POINTS, 'items': items}


def _any_length(array):
    """The array schema without its minItems. ``Store._target_plan`` refuses a list that is too short."""
    return {name: value for name, value in array.items() if name != 'minItems'}


# Not closed: a snapshot of acoustic.history is a measurement as it is.
_MEASUREMENT = {'type': 'object', 'properties': {
    'freqs_hz': _measured(_MEASURED_HZ), 'db': _measured(_LEVEL),
    'bands': _any_length(_measured(_object({'freq_hz': _MEASURED_HZ, 'db': _LEVEL}, ['freq_hz', 'db'])))}}


def _driver(role):
    """The name of a preset, or the specs from a data sheet. crossover_advisor checks how they fit together."""
    kind, limits = crossover_advisor.ROLE_KIND[role], crossover_advisor.DRIVER_LIMITS
    specs = {'name': _string(crossover_advisor.MAX_NAME),
             **{key: _bounded('number', limits[key]) for key in ('fs_hz', 'sensitivity_db', 'f_low_hz', 'f_high_hz')}}
    if role == 'sub':
        specs.update(enclosure={'type': 'string', 'enum': ['sealed', 'ported']},
                     port_tuning_hz=_bounded('number', limits['port_tuning_hz']))
    presets = [name for name, preset in crossover_advisor.DRIVER_PRESETS.items() if preset['kind'] == kind]
    return {'anyOf': [{'type': 'string', 'enum': presets}, _object(specs, ['enclosure'] if role == 'sub' else [])]}


# Any positive request: one that is too low for the tweeter is raised to its floor, not refused.
_CROSSOVER_HZ = {'type': 'number', 'exclusiveMinimum': 0, 'maximum': 20000}
_PATH_M = {'type': 'number', 'exclusiveMinimum': 0, 'maximum': 100}
_ROOM_M, _BOUNDARY_M = (_bounded('number', limits) for limits in (room_acoustics.ROOM_M, room_acoustics.BOUNDARY_M))
_SPEED = _bounded('number', room_acoustics.SPEED_MPS)

_SECONDS, _CLARITY, _SHARE = (_nullable(_bounded('number', limits)) for limits in (
    room_decay.RT60_S, room_decay.CLARITY_DB, room_decay.PERCENT))
# An RT60 in seconds, or the decay and clarity values of a band as decay.analyze returns them.
_DECAY_VALUES = {'anyOf': [_bounded('number', room_decay.RT60_S), _object({
    **dict.fromkeys(room_decay.BAND_FIELDS, _SECONDS),
    **{name: _SHARE if name == 'd50_pct' else _CLARITY for name in room_decay.CLARITY_FIELDS}})]}
_SCHEDULE_ID = {'type': 'string', 'pattern': f'^{playback_schedules.RULE_ID}$'}
_CLOCK_TIME = {'type': 'string', 'pattern': f'^{playback_schedules.HHMM}$'}
_NOW = _string(64)  # playback_schedules.local_time checks the format


def _list(items, limits):
    return {'type': 'array', 'minItems': limits[0], 'maxItems': limits[1], 'items': items}


def _up_to(high):
    return {'type': 'number', 'exclusiveMinimum': 0, 'maximum': high}


_SUBS, _SEATS = multisub_optimizer.SUB_COUNT, multisub_optimizer.SEAT_COUNT
# A position or the size of a room; multisub_optimizer checks each axis.
_METRES_3 = _list(_bounded('number', (0, max(high for _, high in multisub_optimizer.ROOM_M))), (3, 3))
_PORT_TUNING = _bounded('number', multisub_optimizer.PORT_TUNING_HZ)
_SYNC_NAME, _SYNC_RATE = _string(zone_sync.MAX_NAME), _bounded('number', zone_sync.SAMPLE_RATE_HZ)
MAX_DOORWAYS = 64
# Far more than a calibration file needs. The time to read a line grows with the square of its length.
MAX_CALIBRATION_CHARS, MAX_CALIBRATION_LINE = 256 * 1024, 256

AUDIT_DIRECTORY, MAX_AUDIT_FILES = 'audit-reports', 128
# Arguments of one group of operations. Here a name may mean something else than in _TYPES.
_GROUP_TYPES = {
    'routing': {
        'id': _RULE_ID, 'rule_id': _RULE_ID, 'template_id': _RULE_ID, 'source': _SOURCE, 'day': _DAY, 'time': _HHMM,
        'rule': _object(_RULE, ['id', 'name', 'source', 'actions']),
        'overrides': _object({**_RULE, 'window': _nullable(_object(_WINDOW))}),  # merged with the template by field
        'timestamp': _string(40),
        'merge_safety_caps': {'type': 'boolean'},
        'replace': {'type': 'boolean'},
    },
    'target': {
        'id': _CURVE_ID, 'curve_id': _CURVE_ID, 'target_id': _CURVE_ID, 'curve': _CURVE,
        'target_curve': {**_CURVE, 'properties': {
            **_CURVE['properties'], 'points': _any_length(_CURVE['properties']['points'])}},
        'measurement': _MEASUREMENT,
        'max_bands': _bounded('integer', (0, target_curves.MAX_BANDS)),
        'min_freq_hz': _bounded('number', target_curves.FREQ_HZ),
        'max_freq_hz': _bounded('number', target_curves.FREQ_HZ),
        'max_cut_db': {'type': 'number', 'minimum': target_curves.GAIN_DB[0], 'exclusiveMaximum': 0},
        'min_peak_db': _bounded('number', target_curves.MIN_PEAK_DB),
        'q_range': {'type': 'array', 'minItems': 2, 'maxItems': 2, 'items': _bounded('number', target_curves.Q)},
        'sample_rate_hz': _bounded('integer', target_curves.SAMPLE_RATE_HZ),
        'reference_level_db': _LEVEL,
        'tweeter_floor_hz': _bounded('number', (target_curves.TWEETER_FLOOR_HZ, target_curves.FREQ_HZ[1])),
    },
    'audit': {
        'include_markdown': {'type': 'boolean'},
        'format': {'type': 'string', 'enum': ['both', *audit_report.FORMATS]},
        # A plain name without a dot or a slash, so it cannot leave the directory.
        'filename': {'type': 'string', 'pattern': '^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$'},
        'overwrite': {'type': 'boolean'},
    },
    'crossover': {
        'topology': {'type': 'string', 'enum': list(crossover_advisor.TOPOLOGIES)},
        'slope': {'type': 'string', 'enum': list(crossover_advisor.SLOPES)},
        **{f'{role}_driver': _driver(role) for role in crossover_advisor.ROLE_KIND},
        'requested_main_sub_hz': _CROSSOVER_HZ, 'requested_tweeter_hz': _CROSSOVER_HZ,
        'sample_rate_hz': _bounded('integer', crossover_advisor.SAMPLE_RATE_RANGE_HZ),
        'main_distance_m': _PATH_M, 'sub_distance_m': _PATH_M, 'speed_of_sound_mps': _SPEED,
        'measured_phase_diff_deg': _bounded('number', (-360, 360)),
        'plan': {'type': 'object'},  # crossover_advisor.audit_crossover_plan reports what is wrong with it
    },
    'room': {
        'length_m': _ROOM_M, 'width_m': _ROOM_M, 'height_m': _ROOM_M,
        'max_freq_hz': _bounded('number', room_acoustics.MAX_FREQ_HZ),
        'rt60_s': _bounded('number', room_acoustics.RT60_S),
        'speed_of_sound_mps': _SPEED,
        **dict.fromkeys(('front_wall_m', 'side_wall_m', 'floor_m', 'ceiling_m', 'listener_from_front_m'), _BOUNDARY_M),
        'include_placement': {'type': 'boolean'},
        'sub_count': _bounded('integer', (1, room_acoustics.MAX_SUBS)),
        'measurement': _MEASUREMENT,
        'peak_threshold_db': _bounded('number', room_acoustics.PEAK_DB),
        'dip_threshold_db': _bounded('number', room_acoustics.DIP_DB),
    },
    'decay': {
        # room_decay refuses more than MAX_SAMPLES.
        'samples': {'type': 'array', 'minItems': 1,
                    'items': _bounded('number', (-room_decay.MAX_SAMPLE, room_decay.MAX_SAMPLE))},
        'sample_rate_hz': _bounded('number', room_decay.SAMPLE_RATE_HZ),
        'bands': {**_object({str(center): _DECAY_VALUES for center in room_decay.OCTAVE_BANDS_HZ}), 'minProperties': 1},
        'broadband': _DECAY_VALUES,
        'length_m': _ROOM_M, 'width_m': _ROOM_M, 'height_m': _ROOM_M,
        'surface': {'anyOf': [{'type': 'string', 'enum': list(room_decay.SURFACES)},
                              _bounded('number', room_decay.UNIFORM_ABSORPTION)]},
        'room_type': {'type': 'string', 'enum': list(room_decay.ROOM_TYPES)},
        # room_decay.load_profile reports what is wrong with one of these.
        **dict.fromkeys(('profile', 'before', 'after'), {'type': 'object'}),
    },
    'schedule': {
        'id': _SCHEDULE_ID,
        'name': _string(playback_schedules.MAX_NAME),
        'enabled': {'type': 'boolean'},
        'days': {'anyOf': [{'type': 'string', 'enum': ['all']},
                           {'type': 'array', 'minItems': 1, 'maxItems': len(playback_schedules.DAYS),
                            'uniqueItems': True,
                            'items': {'type': 'string', 'enum': list(playback_schedules.DAYS)}}]},
        'start_hhmm': _CLOCK_TIME, 'end_hhmm': _CLOCK_TIME,
        # Null as in a stored rule, so that a rule of schedule.list can be saved again as it is.
        'max_volume_pct': _nullable(_bounded('integer', playback_schedules.VOLUME_CEILING)),
        'scene_id': _nullable(_slug(source_routing.SCENE_ID)),
        'action': {'type': 'string', 'enum': list(playback_schedules.ACTIONS)},
        'now': _NOW, 'timezone': _string(64),
    },
    'sleep_timer': {
        'duration_minutes': _bounded('integer', (1, playback_schedules.MAX_TIMER_MINUTES)),
        'action': {'type': 'string', 'enum': list(playback_schedules.TIMER_ACTIONS)},
        'reason': _string(playback_schedules.MAX_REASON),
        'now': _NOW,
    },
    'bundle': {
        **dict.fromkeys(('name', 'bundle_name'), _string(profile_bundles.MAX_NAME)),
        'mode': {'type': 'string', 'enum': list(profile_bundles.MODES)},
    },
    'multisub': {
        # Items are plain objects: multisub_optimizer checks every field in them, and nested schemas are slow to check.
        'responses': {'type': 'object'},
        'preset': {'type': 'string', 'enum': list(multisub_optimizer.ROOM_PRESETS)},
        'dimensions_m': _METRES_3, 'subs_m': _list(_METRES_3, _SUBS), 'seats_m': _list(_METRES_3, _SEATS),
        'rt60_s': _bounded('number', multisub_optimizer.RT60_S),
        'max_peq': _bounded('integer', (0, multisub_optimizer.MAX_PEQ)),
        # One value for all subs, one for each, or an object by name.
        'ported_tuning_hz': {'anyOf': [_PORT_TUNING, _list(_nullable(_PORT_TUNING), _SUBS), {'type': 'object'}]},
        'sample_rate_hz': _bounded('integer', multisub_optimizer.SAMPLE_RATE_HZ),
        # multisub_optimizer audits these: a delay, polarity or trim outside the limits is a safety violation.
        'alignment': {'anyOf': [{'type': 'object'}, _list({'type': 'object'}, _SUBS)]},
        'plan': {'type': 'object'},
        'shared_peq': _list({'type': 'object'}, (0, multisub_optimizer.MAX_PEQ)),
    },
    'loudness': {
        'preset': {'type': 'string', 'enum': list(loudness_planner.LISTENING_PRESETS)},
        'listening_spl_db': _bounded('number', loudness_planner.LISTENING_SPL_DB),
        'reference_spl_db': _bounded('number', loudness_planner.REFERENCE_SPL_DB),
        'strength': _bounded('number', loudness_planner.STRENGTH),
        'max_cut_db': _bounded('number', loudness_planner.MAX_CUT_DB),
        'sample_rate_hz': _bounded('integer', loudness_planner.SAMPLE_RATE_HZ),
        'sensitivity_db_1w1m': _bounded('number', loudness_planner.SENSITIVITY_DB),
        'amp_power_watts': _up_to(loudness_planner.AMP_WATTS),
        'distance_m': _up_to(loudness_planner.DISTANCE_M),
        'speaker_count': {'type': 'integer', 'enum': list(loudness_planner.SPEAKER_COUNTS)},
        'boundary_gain_db': {'type': 'number', 'enum': list(loudness_planner.BOUNDARY_GAINS_DB)},
        'crest_factor_db': _bounded('number', loudness_planner.CREST_FACTOR_DB),
        'target_avg_spl_db': _bounded('number', loudness_planner.TARGET_SPL_DB),
        # Null as in the inputs of a budget, so that they can be sent again as they are.
        'thermal_power_limit_watts': _nullable(_up_to(loudness_planner.AMP_WATTS)),
        'pre_attenuation_db': _bounded('number', loudness_planner.PRE_ATTENUATION_DB),
    },
    'sync': {
        # Items are plain objects here too: zone_sync checks them, except the type of a zone's name and description.
        'zones': _list({'type': 'object'}, (zone_sync.MIN_ZONES, zone_sync.MAX_ZONES)),
        'mode': {'type': 'string', 'enum': list(zone_sync.SYNC_MODES)},
        'adjacent_pairs': _list({'type': 'object'}, (0, MAX_DOORWAYS)),
        'sample_rate_hz': _SYNC_RATE,
        'reference_zone': _SYNC_NAME,
        # By zone name, or a list. zone_sync checks the offsets, and that a zone has exactly one kind of them.
        'measurements': {'anyOf': [
            {'type': 'object', 'minProperties': zone_sync.MIN_ZONES - 1, 'maxProperties': zone_sync.MAX_ZONES - 1},
            _list({'type': 'object'}, (zone_sync.MIN_ZONES - 1, zone_sync.MAX_ZONES - 1))]},
        'unit': {'type': 'string', 'enum': list(zone_sync.UNITS)},
        'plan': {'type': 'object'},  # zone_sync.audit_zone_sync_plan reports what is wrong with it
    },
    'gain_staging': {
        'dac_preset': {'type': 'string', 'enum': list(gain_staging.DAC_PRESETS)},
        **dict.fromkeys(('dac_max_vrms', 'amp_input_sensitivity_vrms'), _bounded('number', gain_staging.VOLTAGE_VRMS)),
        'dac_max_dbu': _bounded('number', gain_staging.LEVEL_DBU),
        'dac_dynamic_range_db': _up_to(gain_staging.MAX_DYNAMIC_RANGE_DB),
        **dict.fromkeys(('digital_trim_db', 'limiter_ceiling_db', 'analog_pad_db'),
                        _bounded('number', gain_staging.CUT_DB)),
        'amp_gain_db': _bounded('number', gain_staging.AMP_GAIN_DB),
        'speaker_sensitivity_db_1w1m': _up_to(gain_staging.MAX_SENSITIVITY_DB),
        'speaker_impedance_ohm': _up_to(gain_staging.MAX_IMPEDANCE_OHM),
        'distance_m': _up_to(gain_staging.MAX_DISTANCE_M),
        'topology': {'type': 'string', 'enum': list(gain_staging.TOPOLOGIES)},
        'dac_channels': _bounded('integer', gain_staging.DAC_CHANNELS),
        # By role; gain_staging checks the roles, the channels and the trims.
        'channel_map': {'type': 'object'}, 'channel_trims_db': {'type': 'object'},
        'index_base': {'type': 'integer', 'enum': [0, 1]},
        'multi_zone_count': _bounded('integer', (gain_staging.MIN_ZONES, gain_staging.DAC_CHANNELS[1] // 2)),
        'tweeter_hpf_hz': _bounded('number', gain_staging.TWEETER_HPF_HZ),
        'plan': {'type': 'object'},  # gain_staging.audit_gain_staging_plan reports what is wrong with it
    },
    'mic_check': {
        # The contents of a file, never its path. Store._calibration_text checks the size.
        'calibration_text': {'type': 'string'},
        # Rows are objects or lists of numbers; measurement_qa checks every row.
        'points': {'type': 'array',
                   'items': {'anyOf': [{'type': 'object'}, {'type': 'array', 'items': {'type': 'number'}}]}},
        'expected_orientation': {'type': 'string', 'enum': list(measurement_qa.ORIENTATIONS)},
        # Plain objects here too: measurement_qa checks every field that it uses.
        'sweep': {'type': 'object'}, 'sweeps': _list({'type': 'object'}, measurement_qa.SWEEP_COUNT),
        'calibration_report': {'type': 'object'},
    },
    'amp_match': {
        # Plain objects here too: amp_matching checks every field in them.
        'amplifier': {'type': 'object'}, 'cable': {'type': 'object'},
        'speakers': _list({'type': 'object'}, (1, amp_matching.MAX_SPEAKER_ENTRIES)),
        'wiring': {'type': 'string', 'enum': list(amp_matching.WIRING_MODES)},
        'speakers_per_string': _bounded('integer', (2, amp_matching.MAX_SPEAKERS // 2)),
        'distance_m': _bounded('number', amp_matching.DISTANCE_M),
        'target_spl_db': _bounded('number', amp_matching.TARGET_SPL_DB),
        'crest_factor_db': _bounded('number', amp_matching.CREST_FACTOR_DB),
        'room_gain_db': _bounded('number', amp_matching.ROOM_GAIN_DB),
        'awg': _bounded('integer', amp_matching.AWG),
        'length': _up_to(amp_matching.MAX_LENGTH),  # in feet; amp_matching has the limit in metres
        'length_unit': {'type': 'string', 'enum': list(amp_matching.LENGTH_UNITS)},
        'conductor_material': {'type': 'string', 'enum': list(amp_matching.CONDUCTOR_MATERIALS)},
        **dict.fromkeys(('load_impedance_ohm', 'load_min_impedance_ohm', 'load_max_impedance_ohm',
                         'damping_reference_ohm'), _bounded('number', amp_matching.IMPEDANCE_OHM)),
        'amp_damping_factor': _bounded('number', amp_matching.DAMPING_FACTOR),
        'amp_output_impedance_ohm': _bounded('number', amp_matching.OUTPUT_IMPEDANCE_OHM),
        'target_loss_db': _bounded('number', amp_matching.TARGET_LOSS_DB),
        'target_resistance_pct': _bounded('number', amp_matching.RESISTANCE_PCT),
        'plan': {'type': 'object'},  # amp_matching.audit_amp_matching_plan reports what is wrong with it
    },
    'treatment': {
        'thickness_mm': _bounded('number', treatment_planner.THICKNESS_MM),
        'flow_resistivity_pa_s_m2': _bounded('number', treatment_planner.FLOW_RESISTIVITY),
        'preset': {'type': 'string', 'enum': list(treatment_planner.MATERIAL_PRESETS)},
        'air_gap_mm': _bounded('number', treatment_planner.AIR_GAP_MM),
        'frequencies_hz': _list(_bounded('number', treatment_planner.FREQUENCY_HZ),
                                (1, treatment_planner.MAX_FREQUENCIES)),
        # [length, width, height] or an object. treatment_planner checks what is in it, and every panel and trap.
        'room_dimensions_m': {'type': ['array', 'object'], 'items': {'type': 'number'}},
        'panels': _list({'type': 'object'}, (0, treatment_planner.MAX_ENTRIES)),
        'bass_traps': _list({'type': 'object'}, (0, treatment_planner.MAX_ENTRIES)),
        'baseline_rt60_s': _bounded('number', treatment_planner.BASELINE_RT60_S),
        'target_rt60_s': _bounded('number', treatment_planner.TARGET_RT60_S),
        'surface_preset': {'type': 'string', 'enum': list(treatment_planner.SURFACE_PRESETS)},
        'target_mode_hz': _bounded('number', treatment_planner.TRAP_HZ),
        'plan': {'type': 'object'},  # treatment_planner.audit_treatment_plan reports what is wrong with it
    },
    'dsp_lint': {
        # dsp_linter reports what is wrong with a configuration.
        **dict.fromkeys(('config', 'before_config', 'after_config'), {'type': 'object'}),
        'sample_rate_hz': _bounded('integer', dsp_linter.SAMPLE_RATE_HZ),
        'frequencies_hz': _list(_bounded('number', dsp_linter.FREQUENCY_HZ), (1, dsp_linter.MAX_FREQUENCIES)),
        'speaker_mode': {'type': 'string', 'enum': list(dsp_linter.SPEAKER_MODES)},
        # Numbers from 0, or labels.
        **dict.fromkeys(('tweeter_channels', 'ported_sub_channels'), _list(
            {'type': ['integer', 'string'], 'minimum': 0, 'maximum': dsp_linter.MAX_CHANNELS - 1, 'minLength': 1,
             'maxLength': dsp_linter.MAX_LABEL}, (1, dsp_linter.MAX_CHANNELS))),
        'tweeter_hpf_floor_hz': _bounded('number', dsp_linter.TWEETER_FLOOR_HZ),
        'port_tuning_hz': _bounded('number', dsp_linter.PORT_TUNING_HZ),
        'max_gain_db': _bounded('number', dsp_linter.MAX_GAIN_DB),
    },
    'coverage': {
        # Plain objects here too: coverage_advisor checks every field in them.
        'room': {'type': 'object'},
        'speakers': _list({'type': 'object'}, (1, coverage_advisor.MAX_SPEAKERS)),
        'zones': _list({'type': 'object'}, (1, coverage_advisor.MAX_ZONES)),
        **dict.fromkeys(('grid_x', 'grid_y'), _bounded('integer', coverage_advisor.GRID_CELLS)),
        'listener_height_m': _bounded('number', coverage_advisor.EAR_HEIGHT_M),
        'plan': {'type': 'object'},  # coverage_advisor.audit_coverage_plan reports what is wrong with it
    },
    'imaging': {
        # imaging_advisor checks every field in the objects.
        **dict.fromkeys(('room', 'speakers', 'listener', 'absorption'), {'type': 'object'}),
        # The height of the room given is the real limit.
        'workbench_height_m': _bounded('number', (imaging_advisor.MIN_BOUNDARY_M, imaging_advisor.HEIGHT_M[1])),
        'speed_of_sound_mps': _bounded('number', room_acoustics.SPEED_MPS),
        'plan': {'type': 'object'},  # imaging_advisor.audit_imaging_plan reports what is wrong with it
    },
    'phase': {
        'pair': {'type': 'string', 'enum': list(phase_advisor.PAIRS)},
        'crossover_topology': {'type': 'string', 'enum': list(phase_advisor.TOPOLOGIES)},
        'crossover_hz': _bounded('number', phase_advisor.CROSSOVER_LIMITS),
        'delay_ms': _bounded('number', phase_advisor.DELAY_LIMITS),
        **dict.fromkeys(('polarity_a', 'polarity_b'), {'type': 'string', 'enum': list(phase_advisor.POLARITIES)}),
        **dict.fromkeys(('level_a_db', 'level_b_db'), _bounded('number', phase_advisor.LEVEL_LIMITS)),
        'tweeter_hpf_hz': _bounded('number', (phase_advisor.TWEETER_HPF_FLOOR_HZ, phase_advisor.CROSSOVER_LIMITS[1])),
        **dict.fromkeys(('freq_min_hz', 'freq_max_hz'), _bounded('number', phase_advisor.FREQ_LIMITS)),
        'points': _bounded('integer', phase_advisor.POINT_LIMITS),
        # phase_advisor checks how many there are and every field in them.
        **dict.fromkeys(('measured_phase_difference', 'sections', 'measured'),
                        {'type': 'array', 'items': {'type': 'object'}}),
        'plan': {'type': 'object'},  # phase_advisor.audit_phase_plan reports what is wrong with it
    },
    'profile_diff': {
        # profile_diff_advisor checks both profiles, and its audit reports what is wrong with inputs and result.
        **dict.fromkeys(('before', 'after', 'inputs', 'result'), {'type': 'object'}),
        'max_safe_ceiling_dbfs': _bounded('number', profile_diff_advisor.SAFE_CEILING_DBFS),
        'notes': _string(profile_diff_advisor.MAX_NOTES),
    },
    'power': {
        # power_grounding_advisor checks how many loads and fixes there are and every field in them.
        'loads': {'type': 'array', 'items': {'type': 'object'}},
        'circuit': {'type': 'string', 'enum': list(power_grounding_advisor.CIRCUIT_PRESETS)},
        'voltage_v': _bounded('number', power_grounding_advisor.VOLTAGE_V),
        'breaker_amps': _bounded('number', power_grounding_advisor.BREAKER_AMPS),
        'length_m': _bounded('number', power_grounding_advisor.LENGTH_M),
        'wire_awg': {'type': 'integer', 'enum': list(power_grounding_advisor.COPPER_OHM_PER_M)},
        **dict.fromkeys(('gfci', 'cable_tv_or_antenna_connected'), {'type': 'boolean'}),
        'interconnect': {'type': 'string', 'enum': list(power_grounding_advisor.INTERCONNECTS)},
        'symptom': {'type': 'string', 'enum': list(power_grounding_advisor.SYMPTOMS)},
        'observed_hz': _bounded('number', power_grounding_advisor.OBSERVED_HZ),
        'mains_hz': {'type': 'integer', 'enum': list(power_grounding_advisor.MAINS_HZ)},
        'ac_circuits': _bounded('integer', power_grounding_advisor.AC_CIRCUITS),
        'usb_connection': {'type': 'string', 'enum': list(power_grounding_advisor.USB_CONNECTIONS)},
        'parallel_power_cable_run_m': _bounded('number', power_grounding_advisor.PARALLEL_RUN_M),
        'proposed_fixes': {'type': 'array', 'items': {'anyOf': [{'type': 'string'}, {'type': 'object'}]}},
        'plan': {'type': 'object'},  # power_grounding_advisor.audit_power_plan reports what is wrong with it
    },
    'noise_floor': {
        'preset': {'type': 'string', 'enum': list(noise_floor_advisor.NOISE_PRESETS)},
        # By band, or a list from 63 Hz to 8 kHz. noise_floor_advisor checks that all eight are there.
        'octave_bands_db': {'anyOf': [{'type': 'object'},  # by band, or a list from 63 Hz to 8 kHz
                                       {'type': 'array', 'items': _bounded('number', noise_floor_advisor.LEVEL_DB)}]},
        **dict.fromkeys(('ambient_dba', 'ambient_dbc'), _bounded('number', noise_floor_advisor.LEVEL_DB)),
        **dict.fromkeys(('target_listening_dba', 'target_spl_dba'), _bounded('number', noise_floor_advisor.TARGET_DBA)),
        'session_minutes': _bounded('number', (noise_floor_advisor.MIN_MINUTES, noise_floor_advisor.MAX_SESSION_MINUTES)),
        'safe_ceiling_dba': _bounded('number', noise_floor_advisor.SAFE_CEILING_DBA),
        'hearing_protection_nrr': _bounded('number', noise_floor_advisor.NRR_DB),
        # noise_floor_advisor checks how many there are and every field in them.
        'segments': {'type': 'array', 'items': {'type': 'object'}},
        'plan': {'type': 'object'},  # noise_floor_advisor.audit_noise_plan reports what is wrong with it
    },
    'enclosure': {
        'preset': {'type': 'string', 'enum': list(enclosure_advisor.DRIVER_PRESETS)},
        # enclosure_advisor checks every field in the objects, and how many candidates there are.
        **dict.fromkeys(('driver', 'port'), {'type': 'object'}),
        'candidates': {'type': 'array', 'items': {'type': 'object'}},
        'alignment': {'type': 'string', 'enum': list(enclosure_advisor.ALIGNMENTS)},
        'vb_liters': _bounded('number', enclosure_advisor.VB_LITERS),
        'fb_hz': _bounded('number', enclosure_advisor.FB_HZ),
        'input_power_watts': _bounded('number', enclosure_advisor.INPUT_POWER_W),
        'subsonic_hpf_hz': _bounded('number', enclosure_advisor.SUBSONIC_HPF_HZ),
        'subsonic_hpf_type': {'type': 'string', 'enum': list(enclosure_advisor.HPF_TYPES)},
        'target_qtc': _bounded('number', enclosure_advisor.TARGET_QTC),
        'goal': {'type': 'string', 'enum': list(enclosure_advisor.GOALS)},
        'plan': {'type': 'object'},  # enclosure_advisor.audit_enclosure_plan reports what is wrong with it
    },
    'bom': {
        'topology': {'type': 'string', 'enum': list(bom_advisor.TOPOLOGIES)},
        # bom_advisor checks every field in the objects, and how many entries a list has.
        **dict.fromkeys(('dac', 'cables', 'bringup_accessories'), {'type': 'object'}),
        **dict.fromkeys(('amps', 'speakers', 'items'), {'type': 'array', 'items': {'type': 'object'}}),
        'distance_m': _bounded('number', bom_advisor.DISTANCE_M),
        'f_protect_hz': _bounded('number', bom_advisor.PROTECT_HZ),
        'budget_usd': _bounded('number', bom_advisor.BUDGET_USD),
        **dict.fromkeys(('measurement_mic', 'tweeter_protection_cap'), {'type': 'boolean'}),
        'plan': {'type': 'object'},  # bom_advisor.audit_bom_plan reports what is wrong with it
    },
    'listening_test': {
        # listening_test_advisor checks how many configurations there are and every field in them.
        'configs': {'type': 'array', 'items': {'type': 'object'}},
        'tolerance_db': _bounded('number', listening_test_advisor.TOLERANCE_DB),
        'max_cut_db': _bounded('number', listening_test_advisor.MAX_CUT_DB),
        'test_type': {'type': 'string', 'enum': list(listening_test_advisor.TEST_TYPES)},
        'trials': _bounded('integer', (1, listening_test_advisor.MAX_TRIALS)),  # fewer for a plan, see below
        **dict.fromkeys(('correct', 'prefer_a', 'prefer_b'),
                        _bounded('integer', (0, listening_test_advisor.MAX_TRIALS))),
        'alpha': {'type': 'number', 'exclusiveMinimum': 0, 'exclusiveMaximum': 0.5},
        'target_power': {'type': 'number', 'exclusiveMinimum': 0, 'exclusiveMaximum': 1},
        # Above chance, which depends on the test type: listening_test_advisor checks that.
        'expected_accuracy': {'type': 'number', 'exclusiveMinimum': 0, 'maximum': 1},
        'seed': _bounded('integer', (0, listening_test_advisor.MAX_SEED)),
        'listening_spl_dba': _bounded('number', listening_test_advisor.LISTENING_SPL_DBA),
        'clip_seconds': _bounded('number', listening_test_advisor.CLIP_SECONDS),
        'rest_seconds': _bounded('number', listening_test_advisor.REST_SECONDS),
        'plan': {'type': 'object'},  # listening_test_advisor.audit_listening_test reports what is wrong with it
    },
    'maintenance': {
        # maintenance_advisor checks every metric in the two checkups.
        **dict.fromkeys(('baseline', 'current'), {'type': 'object'}),
        **dict.fromkeys(_MAINTENANCE_FIELDS[:-1], _bounded('number', (0, maintenance_advisor.MAX_DAYS))),
        'environment_class': {'type': 'string', 'enum': list(maintenance_advisor.ENVIRONMENTS)},
        'plan': {'type': 'object'},  # maintenance_advisor.audit_maintenance_plan reports what is wrong with it
    },
    'rack_thermal': {
        # rack_thermal_advisor checks how many devices there are and every field in them.
        'devices': {'type': 'array', 'items': {'type': 'object'}},
        'total_heat_w': _bounded('number', rack_thermal_advisor.TOTAL_HEAT_W),
        'ambient_c': _bounded('number', rack_thermal_advisor.AMBIENT_C),
        'ambient_f': _bounded('number', rack_thermal_advisor.AMBIENT_F),
        **dict.fromkeys(('cabinet_width_mm', 'cabinet_height_mm', 'cabinet_depth_mm'),
                        _bounded('number', rack_thermal_advisor.CABINET_MM)),
        'cabinet_volume_l': _bounded('number', rack_thermal_advisor.CABINET_L),
        'cabinet_surface_m2': _bounded('number', rack_thermal_advisor.CABINET_M2),
        'cabinet_material': {'type': 'string', 'enum': list(rack_thermal_advisor.SURFACE_W_PER_M2K)},
        'target_max_internal_c': _bounded('number', rack_thermal_advisor.TARGET_C),
        'dust_filter_class': {'type': 'string', 'enum': list(rack_thermal_advisor.FILTER_FACTORS)},
        'intake_exhaust_layout': {'type': 'string', 'enum': list(rack_thermal_advisor.LAYOUTS)},
        'vent_area_cm2': _bounded('number', rack_thermal_advisor.VENT_CM2),
        'fan_cfm': _bounded('number', rack_thermal_advisor.FAN_CFM),
        'fan_count': _bounded('integer', rack_thermal_advisor.FAN_COUNT),
        'fan_dba_at_1m': _bounded('number', rack_thermal_advisor.FAN_DBA),
        'plan': {'type': 'object'},  # rack_thermal_advisor.audit_rack_thermal_plan reports what is wrong with it
    },
    'environment': {
        # environment_advisor checks every field in a season.
        **dict.fromkeys(('winter', 'summer', 'baseline', 'current'), {'type': 'object'}),
        **dict.fromkeys(('ambient_temp_c', 'baseline_temp_c', 'equipment_surface_temp_c'),
                        _bounded('number', environment_advisor.TEMPERATURE_C)),
        **dict.fromkeys(('relative_humidity_pct', 'baseline_humidity_pct'),
                        _bounded('number', environment_advisor.HUMIDITY_PCT)),
        'pressure_kpa': _bounded('number', environment_advisor.PRESSURE_KPA),
        'distance_m': _bounded('number', environment_advisor.DISTANCE_M),
        # environment_advisor checks how many there are.
        'room_modes_hz': {'type': 'array', 'items': _bounded('number', environment_advisor.FREQUENCY_HZ)},
        'port_tuning_hz': _bounded('number', environment_advisor.FREQUENCY_HZ),
        'amp_max_ambient_c': _bounded('number', environment_advisor.AMP_MAX_AMBIENT_C),
        'amp_min_operating_c': _bounded('number', environment_advisor.AMP_MIN_OPERATING_C),
        'amp_topology': {'type': 'string', 'enum': list(environment_advisor.AMP_TOPOLOGIES)},
        'enclosure_type': {'type': 'string', 'enum': list(environment_advisor.ENCLOSURE_TYPES)},
        'surround_material': {'type': 'string', 'enum': list(environment_advisor.SURROUNDS)},
        'dust_class': {'type': 'string', 'enum': list(environment_advisor.DUST_CLASSES)},
        # Like IP54, IP5X or 54. environment_advisor checks the digits.
        'equipment_ip_rating': {'anyOf': [_string(4), _bounded('integer', (0, 69))]},
        'has_fan_or_filter': {'type': 'boolean'},
        'ventilation_clearance_cm': _bounded('number', environment_advisor.CLEARANCE_CM),
        'duty_hours': _bounded('number', environment_advisor.DUTY_HOURS),
        'plan': {'type': 'object'},  # environment_advisor.audit_environment_plan reports what is wrong with it
    },
    'cabling': {
        'awg': _bounded('integer', cabling_advisor.AWG),
        'conductor': {'type': 'string', 'enum': list(cabling_advisor.CONDUCTORS)},
        'length_m': _bounded('number', cabling_advisor.LENGTH_M),
        'length_ft': _bounded('number', cabling_advisor.LENGTH_FT),
        'nominal_impedance_ohm': _bounded('number', cabling_advisor.NOMINAL_OHM),
        'min_impedance_ohm': _bounded('number', cabling_advisor.MIN_OHM),
        'amp_damping_factor': _bounded('number', cabling_advisor.DAMPING_FACTOR),
        'continuous_power_w': _bounded('number', cabling_advisor.WATTS),
        'routing': {'type': 'string', 'enum': list(cabling_advisor.ROUTINGS)},
        'jacket_rating': {'type': 'string', 'enum': list(cabling_advisor.JACKET_RATINGS)},
        'topology': {'type': 'string', 'enum': list(cabling_advisor.TOPOLOGIES)},
        'source_impedance_ohm': _bounded('number', cabling_advisor.SOURCE_OHM),
        'load_impedance_ohm': _bounded('number', cabling_advisor.LOAD_OHM),
        'capacitance_pf_per_m': _bounded('number', cabling_advisor.CAPACITANCE_PF_PER_M),
        'parallel_ac_exposure': {'type': 'string', 'enum': list(cabling_advisor.AC_EXPOSURES)},
        'plan': {'type': 'object'},  # cabling_advisor.audit_cabling_plan reports what is wrong with it
    },
}


def _operation_schema(operation, required, optional):
    types = {**_TYPES, **_GROUP_TYPES.get(operation.split('.')[0], {})}
    return _object({name: types[name] for name in required + optional}, required)


OPERATION_SCHEMAS = {op: _operation_schema(op, *fields) for op, fields in SCHEMAS.items()}
for _operation, _names in (('routing.get', ('rule_id', 'id')), ('routing.delete', ('rule_id', 'id')),
                           ('target.get', ('curve_id', 'id')), ('target.delete', ('curve_id', 'id'))):
    # Exactly one of the two names.
    OPERATION_SCHEMAS[_operation]['oneOf'] = [{'type': 'object', 'required': [name]} for name in _names]
# At least one of the two. _target_plan refuses both together.
OPERATION_SCHEMAS['target.synthesize']['anyOf'] = [
    {'type': 'object', 'required': [name]} for name in ('target_curve', 'target_id')]
# At least one value, one source of the heat (rack_thermal_advisor refuses both), a whole pair of seasons, and one
# length (cabling_advisor refuses both).
for _operation, _choices in (('maintenance.plan_schedule', [[name] for name in _MAINTENANCE_FIELDS]),
                             ('rack_thermal.plan_ventilation', [['devices'], ['total_heat_w']]),
                             ('environment.compare_seasons', [['winter', 'summer'], ['baseline', 'current']]),
                             ('cabling.evaluate_speaker_run', [['length_m'], ['length_ft']]),
                             ('cabling.evaluate_interconnect_run', [['length_m'], ['length_ft']])):
    OPERATION_SCHEMAS[_operation]['anyOf'] = [{'type': 'object', 'required': names} for names in _choices]
# The rollout log is longer than the acoustic history, whose limit has the same name.
OPERATION_SCHEMAS['fleet.history']['properties']['limit'] = {
    'type': 'integer', 'minimum': 1, 'maximum': fleet_profiles.DEFAULT_MAX_EVENTS}
# A plan lists every trial, so it has fewer than a finished test may have.
OPERATION_SCHEMAS['listening_test.plan']['properties']['trials'] = _bounded(
    'integer', (1, listening_test_advisor.MAX_PLAN_TRIALS))


# Names given by a program, not by a person. The first message makes a better title.
DEFAULT_NAMES = frozenset({'Conversation', 'Listening room conversation', 'Agent request'})
MAX_TITLE_CHARS, DERIVED_TITLE_CHARS = 120, 60
EXPORT_FORMAT, EXPORT_VERSION = 'garage-audio-agent-session', 1


def _upgrade(record):
    """A stored record with a default for every field that an older version did not write."""
    if not isinstance(record, dict) or not isinstance(record.get('id'), str):
        raise AgentFailure('storage_invalid', 'Private agent storage unavailable')
    created = record.get('created_at') or 0
    for key, value in (('version', 1), ('name', 'Conversation'), ('room_id', None), ('created_at', created),
                       ('updated_at', created), ('state', 'idle'), ('items', []), ('runs', []), ('last_error', None)):
        if record.get(key) is None:
            record[key] = value
    if not isinstance(record['name'], str):
        record['name'] = 'Conversation'
    if not isinstance(record.get('title'), str) or not isinstance(record.get('title_source'), str):
        name = agent_runtime.plain_text(record['name'], MAX_TITLE_CHARS)
        record['title'], record['title_source'] = name or 'Conversation', 'custom'
        if not name or name in DEFAULT_NAMES:
            record['title_source'] = 'default'
            first = next((_text(item) for item in record['items'] if item.get('role') == 'user' and _text(item)), '')
            _derive_title(record, first)
    return record


def _derive_title(record, message):
    """Name a conversation after its first message, unless it was named already."""
    if record['title_source'] == 'default':
        title = agent_runtime.plain_text(agent_guard.redact(message), DERIVED_TITLE_CHARS)
        if title:
            record.update(title=title, title_source='message')


def _text(item):
    return item['content'].strip() if isinstance(item.get('content'), str) else ''


def _calls(record):
    """(tool result item, arguments of its call or None), in order. Damaged older calls are tolerated."""
    arguments = {}
    for item in record['items']:
        for call in item.get('tool_calls') or [] if isinstance(item.get('tool_calls'), list) else []:
            if isinstance(call, dict) and isinstance(call.get('id'), str):
                arguments[call['id']] = call.get('arguments')
        if item.get('role') == 'tool':
            yield item, arguments.get(item.get('tool_call_id'))


def _statistics(record):
    """Counted from the messages, so conversations saved by an older version have them too."""
    items, runs = record['items'], [run for run in record['runs'] if isinstance(run, dict)]
    times = [item.get('created_at') for item in items]
    times += [run.get(key) for run in runs for key in ('created_at', 'finished_at')]
    times += [record['created_at'], record.get('cleared_at')]
    if items and not runs:  # nothing else says when an older conversation ended
        times.append(record['updated_at'])
    return {'message_count': sum(item.get('role') in ('user', 'assistant') and bool(_text(item)) for item in items),
            'mutating_tool_call_count': sum(agent_runtime.is_mutating(item.get('name'), arguments)
                                            for item, arguments in _calls(record)),
            'last_activity': max(t for t in times if isinstance(t, (int, float)))}


# Refusals of the stores that are not plain invalid values.
_REFUSALS = {'rule_not_found': 'not_found', 'unknown_target': 'not_found', 'rule_limit': 'storage_limit',
             'curve_limit': 'storage_limit', 'rules_unreadable': 'storage_invalid',
             'store_unreadable': 'storage_invalid', 'state_busy': 'state_busy',
             'builtin_protected': 'builtin_protected', 'safety_violation': 'safety_violation',
             'unsafe_plan': 'safety_violation',
             **dict.fromkeys(('schedule_not_found', 'scene_not_found'), 'not_found'),
             **dict.fromkeys(('schedule_limit', 'store_full'), 'storage_limit'),
             **dict.fromkeys(('schedules_unreadable', 'schedules_not_saved', 'scenes_unreadable', 'state_dir_missing',
                              'state_unreadable', 'export_failed', 'backup_failed', 'write_failed', 'restore_failed'),
                             'storage_invalid')}


def _refusal(error):
    """The AgentFailure for a refusal of a store or planner, whose messages and requirements hold no private value."""
    return AgentFailure(_REFUSALS.get(error.code, 'invalid_request'), str(error), getattr(error, 'requirements', ()))


def _bundle_refusal(error, bundle):
    """As ``_refusal``, and with every reason why ``bundle`` is not accepted."""
    failure = _refusal(error)
    if error.code == 'bundle_invalid':
        # The listed errors are cut after a number of them; the summary has every code.
        codes = profile_bundles.validate_bundle(bundle)['safety_summary']['violations']
        if SAFETY_CODES.intersection(codes):
            failure.code = 'safety_violation'
        failure.requirements = ['Correct the source and export it again: ' + ', '.join(codes)]
    if error.details.get('backup_id'):
        failure.requirements.append('The previous files are in backup ' + error.details['backup_id'])
    return failure


def _decay_input(samples=None, sample_rate_hz=None, bands=None, broadband=None):
    """What room_decay.load_profile reads for these arguments, or None if there are none."""
    if samples is not None and bands is not None:
        raise ValueError('Give either samples or bands')
    if (samples is None) != (sample_rate_hz is None):
        raise ValueError('samples and sample_rate_hz must be given together')
    if broadband is not None and bands is None:
        raise ValueError('broadband needs bands')
    if samples is not None:
        return {'samples': samples, 'sample_rate_hz': sample_rate_hz}
    return None if bands is None else {'bands': bands, 'broadband': broadband}


def _verified(plan, passed, cuts=(), delays=(), longest_ms=0.0):
    """The plan, if its own audit passed and, checked again here, nothing in it boosts or has a delay out of range."""
    if not passed or plan.get('applied', False) is not False or not all(gain <= 0 for gain in cuts) \
            or not all(0 <= delay <= longest_ms for delay in delays):
        raise AgentFailure('safety_violation', 'The plan broke a safety limit; no plan was made')
    return {'applied': False, **plan}


def _loudness_cuts(contour):
    return [contour['max_gain_db'], *contour['curve_db'], *contour['predicted_db'],
            *(band['gain_db'] for band in contour['filters'])]


def _budget_levels(budget):
    return [budget[name] for name in ('limiter_threshold_dbfs', 'safe_volume_trim_dbfs', 'required_attenuation_db')]


def _staging_cuts(analysis):
    given, advice = analysis['inputs'], analysis['recommendations']
    return [*(given[name] for name in ('digital_trim_db', 'limiter_ceiling_db', 'analog_pad_db')),
            advice['recommended_digital_trim_db'], advice['recommended_limiter_ceiling_db']]


def _matrix_cuts(matrix):
    outputs = [*matrix['channels'], *(output for mixer in matrix['camilladsp_preview']['mixers'].values()
                                      for output in mixer['mapping'])]
    return [*(channel['trim_db'] for channel in matrix['channels']),
            *(source['gain'] for output in outputs for source in output['sources'])]


def _values_of(value, name):
    """Every value with this field name, at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == name:
                yield item
            yield from _values_of(item, name)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _values_of(item, name)


def _audit_crossover(plan):
    """crossover_advisor.audit_crossover_plan, which checks a tweeter only in the topologies that have one.
    A tweeter in another topology would go unchecked, so here that is a violation too."""
    audit = crossover_advisor.audit_crossover_plan(plan)
    topology = plan.get('topology')
    if topology in crossover_advisor.TOPOLOGIES and topology not in crossover_advisor.BIAMP_TOPOLOGIES:
        found = [f'{section}.{key}' for section, key in (
            ('bands', 'tweeter'), ('channels', 'tweeter'), ('drivers', 'tweeter'), ('crossovers', 'tweeter_hz'))
            if isinstance(plan.get(section), dict) and plan[section].get(key) is not None]
        if found:
            audit['violations'].append(f'topology {topology} has no tweeter output, but the plan has '
                                       f'{", ".join(found)}: its protection cannot be checked')
            audit['safe'] = False
    return {'status': 'pass' if audit['safe'] else 'fail', **audit}


def _reposition(sbir):
    """For every predicted null, the nearest distances that move it away from the others. Never a boost."""
    action, do_not_boost = room_acoustics.CLASSES['sbir_null']
    distances = {item['boundary']: item['distance_m'] for item in sbir['boundaries']}
    out = []
    for item in sbir['boundaries']:
        name, distance, options = item['boundary'], item['distance_m'], []
        for factors in ((1 / 1.3, 1 / 1.6, 1 / 2), (1.3, 1.6, 2)):  # the nearest one closer, then one farther
            for factor in factors:
                new = round(distance * factor, 3)
                others = {other: value for other, value in distances.items() if other != name}
                opposite = {'floor': 'ceiling', 'ceiling': 'floor'}.get(name)
                if opposite in others:  # closer to one is farther from the other
                    others[opposite] += distance - new
                low, high = room_acoustics.BOUNDARY_M
                if all(low <= value <= high for value in (new, *others.values())) and all(
                        max(new, value) / min(new, value) >= room_acoustics.STAGGER for value in others.values()):
                    options.append({'distance_m': new, 'null_hz': round(sbir['speed_of_sound_mps'] / (4 * new), 2)})
                    break
        words = name.replace('_', ' ')
        out.append({'boundary': name, 'distance_m': distance, 'null_hz': item['null_hz'], 'action': action,
                    'do_not_boost': do_not_boost, 'options': options,
                    'guidance': f'Change the distance to the {words}; that moves this null, it does not remove it. '
                                'Use an option only if it fits the room, and measure again. Do not boost the null.'})
    return out


def _moment(text):
    """A datetime from ISO 8601 text with a date and a time. Without an offset it is local time."""
    try:
        if len(text) <= 10:  # only a date, which would silently mean midnight
            raise ValueError
        moment = datetime.datetime.fromisoformat(text)
        return moment.astimezone() if moment.tzinfo else moment
    except (ValueError, OverflowError, OSError):
        raise AgentFailure('invalid_request',
                           'timestamp: a date and time in ISO 8601, such as 2026-01-31T22:30') from None


def _valid(operation, args):
    try:
        validate(OPERATION_SCHEMAS[operation], args)
    except OpsError:
        return False
    return True


class Store:
    """Bounded anchored JSON storage; caller owns Application thread/process lock."""
    def __init__(self, root):
        self.root = Path(root)
        self.fd = None
        self.environ = os.environ
        self.clock = time.time  # of the budget; tests replace it
        self.provider_factory = agent_runtime.Provider  # tests replace it with a scripted provider
        self.runs, self.runs_lock, self.stopping = {}, threading.Lock(), False
        self.acoustic = acoustic_history.AcousticHistoryStore(self.root / acoustic_history.DEFAULT_FILENAME)
        self.fleet = fleet_profiles.FleetStore(self.root)
        self.schedules = playback_schedules.ScheduleStore(self.root / 'playback-schedules.json')
        self.scenes = listening_scenes.SceneStore(self.root / profile_bundles.SCENES_FILE)
        try:
            root_fd = private_records.open_root(root)
        except (OSError, ValueError):
            raise AgentFailure('storage_invalid', 'Private agent storage unavailable') from None
        try:
            try:
                os.mkdir('agent-sessions', 0o700, dir_fd=root_fd)
            except FileExistsError:
                pass
            self.fd = os.open('agent-sessions', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                              dir_fd=root_fd)
            try:
                self._check_private_directory()
            except Exception:
                self.close()
                raise
        finally:
            os.close(root_fd)

    def _check_private_directory(self):
        info = os.fstat(self.fd)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o077):
            raise AgentFailure('storage_invalid', 'Private agent storage unavailable')

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __del__(self):
        if getattr(self, 'fd', None) is not None:
            self.close()

    def read(self, identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r'[a-f0-9]{32}', identifier):
            raise ValueError('Invalid generated ID')
        self._check_private_directory()
        try:
            fd = os.open(identifier + '.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd)
        except FileNotFoundError:
            raise AgentFailure('not_found', 'Agent session not found') from None
        except OSError:
            raise AgentFailure('storage_invalid', 'Private agent storage unavailable') from None
        with os.fdopen(fd, 'rb') as f:
            info = os.fstat(f.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) & 0o077 or info.st_nlink != 1):
                raise AgentFailure('storage_invalid', 'Private agent storage unavailable')
            data = f.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise AgentFailure('storage_limit', 'Agent record exceeds bounded size')
        return _upgrade(json.loads(data))

    def save(self, record):
        if not re.fullmatch(r'[a-f0-9]{32}', record['id']):
            raise ValueError('Invalid generated ID')
        self._check_private_directory()
        data = json.dumps(record, allow_nan=False).encode()
        if len(data) > MAX_BYTES or len(record['items']) > MAX_ITEMS:
            raise AgentFailure('storage_limit', 'Conversation limit reached; start another session')
        try:
            private_records.write(self.fd, record['id'] + '.json', data)
        except (OSError, ValueError):
            raise AgentFailure('storage_invalid', 'Private agent storage unavailable') from None
        return copy.deepcopy(record)

    def _delete(self, identifier):
        """Remove one conversation that ``read`` accepted. The application lock keeps a run from
        beginning meanwhile, and ``_begin`` takes the two locks in the same order."""
        with self.runs_lock:
            self._refuse_active(identifier)
            try:
                os.unlink(identifier + '.json', dir_fd=self.fd)
                os.fsync(self.fd)
            except FileNotFoundError:
                raise AgentFailure('not_found', 'Agent session not found') from None
            except OSError:
                raise AgentFailure('storage_invalid', 'Private agent storage unavailable') from None
        return {'deleted': True, 'id': identifier}

    def _refuse_active(self, identifier):
        """The caller holds ``runs_lock``."""
        if identifier in self.runs:
            raise AgentFailure('agent_busy', 'The agent is still working in this conversation',
                               ['Wait for it to finish, or cancel that run'])

    def _clear(self, record):
        """Forget the messages, tool calls and runs; id, title, room and creation time stay. A run cannot
        begin meanwhile, for the reason given in ``_delete``."""
        with self.runs_lock:
            self._refuse_active(record['id'])
        now = time.time()
        record.update(items=[], runs=[], state='idle', last_error=None, cleared_at=now,
                      version=record['version'] + 1, updated_at=now)
        if record['title_source'] == 'message':
            record['title_source'] = 'custom'  # keep it: the next message must not rename the conversation
        return self.view(self.save(record))

    def _export(self, record):
        """The conversation and its tool calls as one JSON document without credentials."""
        view, trace = self.view(record), {}
        for run in record['runs']:
            for call in run.get('tool_calls') or []:
                trace[call.get('id')] = (run.get('id'), call)
        calls = []
        for item, arguments in _calls(record):
            run_id, entry = trace.get(item.get('tool_call_id'), (None, {}))
            try:  # structured, so that the values of credential keys are found
                result = json.loads(item['content'])
            except (KeyError, TypeError, ValueError, RecursionError):
                result = item.get('content')
            error = result.get('error') if isinstance(result, dict) else None
            calls.append({'sequence': len(calls) + 1, 'id': item.get('tool_call_id'), 'run_id': run_id,
                          'tool': item.get('name'), 'mutating': agent_runtime.is_mutating(item.get('name'), arguments),
                          'status': 'ok' if item.get('ok') is True else 'error',
                          'error': entry.get('error') or (error if isinstance(error, dict) else None),
                          'duration_ms': entry.get('duration_ms'),  # None: made by an older version, or not run
                          'arguments': arguments, 'result': result})
        document = {
            'format': EXPORT_FORMAT, 'format_version': EXPORT_VERSION, 'exported_at': time.time(),
            'session': {**{k: view.get(k) for k in ('id', 'title', 'room_id', 'version', 'state', 'created_at',
                                                    'updated_at', 'cleared_at', 'last_error')}, **_statistics(record)},
            'messages': [{k: item[k] for k in ('role', 'content', 'created_at', 'partial', 'changes_made',
                                               'change_summary') if k in item}
                         for item in view['items'] if item.get('role') in ('user', 'assistant')
                         and (_text(item) or item.get('changes_made'))],
            'tool_calls': calls,
            'runs': [{**{k: v for k, v in run.items() if k != 'tool_calls'},
                      'tool_call_ids': [call.get('id') for call in run.get('tool_calls') or []]} for run in view['runs']]}
        try:
            clean = json.loads(agent_guard.redact(json.dumps(document, allow_nan=False)))
        except (ValueError, RecursionError):
            clean = {}
        if clean.get('format') != EXPORT_FORMAT:  # redact() withholds what it cannot check
            raise AgentFailure('export_unavailable', 'This conversation could not be checked for credentials, so it '
                               'was not exported', ['Read it in the dashboard instead'])
        return clean

    # ---- configuration and status ----------------------------------------------------------
    def saved_config(self):
        """The saved provider choice, or None. Never a credential. Reading does not create the directory."""
        if not os.path.lexists(self.root / 'agent-config'):
            return None
        with private_records.directory(self.root, 'agent-config') as fd:
            try:
                config = private_records.read(fd, 'config.json', 4096)
            except FileNotFoundError:
                return None
        if not _valid('agent.config.set', config):
            raise AgentFailure('storage_invalid', 'Agent configuration unavailable')
        return config

    def settings(self):
        return agent_runtime.resolve(self.environ, self.saved_config())

    def budget(self):
        return agent_guard.Budget(self.root, self.environ, self.clock)

    def status(self):
        out = {'runtime': 'built-in', 'providers': list(PROVIDERS), 'direct_changes': True,
               'provider_photo_upload': False, 'manual_and_mcp_available': True, 'active_runs': len(self.runs)}
        try:
            settings = self.settings()
        except (AgentFailure, OSError, ValueError) as error:
            if not isinstance(error, AgentFailure):
                error = AgentFailure('storage_invalid', 'Agent configuration unavailable')
            return {**out, 'budget': self.budget().status(), 'state': error.code, 'inference_enabled': False,
                    'provider': None, 'model': None, 'local': None, 'credential_source': None, 'reason': error.message, 'requirements': error.requirements}
        return {**out, 'budget': self.budget().status(settings.local), 'state': 'ready', 'inference_enabled': True,
                'provider': settings.provider, 'model': settings.model, 'local': settings.local, 'credential_source': settings.credential_source,
                'reason': None, 'requirements': []}

    def context(self):
        """What the dashboard shows around a conversation. Reads the configuration only: no write, no
        hardware, no provider request, and nothing about this host."""
        agent = {'state': 'unavailable', 'inference_enabled': False}
        try:
            self.settings()
            agent = {'state': 'ready', 'inference_enabled': True}
        except AgentFailure as error:
            agent['state'] = error.code
        except (OSError, ValueError):
            agent['state'] = 'storage_invalid'
        return {'direct_apply_enabled': True, 'safety_guardrails': agent_runtime.safety_guardrails(),
                'quick_actions': [dict(action) for action in agent_runtime.QUICK_ACTIONS],
                **agent_runtime.tool_inventory(), 'agent': {**agent, 'active_runs': len(self.runs)}}

    def _config(self, operation, args):
        if operation == 'agent.config.set':
            with private_records.directory(self.root, 'agent-config') as fd:
                private_records.write(fd, 'config.json', json.dumps(args, allow_nan=False).encode())
        status = self.status()
        provider = status['provider'] or agent_runtime.ANTHROPIC
        config = self.saved_config() or {
            'provider': provider, 'model': status['model'] or agent_runtime.DEFAULT_MODELS.get(provider, ''),
            'credential_ref': 'application-agent', 'max_turns': agent_runtime.DEFAULT_TURNS,
            'timeout_seconds': agent_runtime.DEFAULT_TIMEOUT}
        return {**config, 'inference_enabled': status['inference_enabled'], 'state': status['state'],
                'active_provider': status['provider'], 'active_model': status['model'],
                'set_by_environment': [name for name, variable in (
                    ('provider', 'GARAGE_AGENT_PROVIDER'), ('provider', 'GARAGE_AGENT_BASE_URL'),
                    ('model', 'GARAGE_AGENT_MODEL')) if self.environ.get(variable, '').strip()]}

    # ---- conversations ---------------------------------------------------------------------
    def view(self, record):
        """What clients see: no provider-specific reasoning blocks, no credential in the arguments of a
        tool call, and the live run state."""
        out = {**record, 'items': [self._item(item) for item in record['items']]}
        run = self.runs.get(record['id'])
        if run is not None:
            out['state'] = 'cancelling' if run.cancel.is_set() else 'running'
        elif out['state'] == 'running':  # the dashboard stopped in the middle of a run
            out['state'] = 'interrupted'
        return out

    @staticmethod
    def _item(item):
        out = {k: v for k, v in item.items() if k != 'native'}
        if isinstance(out.get('tool_calls'), list):
            out['tool_calls'] = [{**call, 'arguments': agent_runtime.redacted_arguments(call['arguments'])}
                                 if isinstance(call, dict) and isinstance(call.get('arguments'), dict) else call
                                 for call in out['tool_calls']]
        return out

    def _acoustic(self, operation, args):
        """Measurement history. It stores and compares numbers; no sound, no hardware and no DSP change."""
        call = {'acoustic.history': self.acoustic.list_snapshots, 'acoustic.record': self.acoustic.record_snapshot,
                'acoustic.compare': self.acoustic.compare_snapshots, 'acoustic.drift': self.acoustic.detect_drift,
                'acoustic.pin_reference': self.acoustic.pin_reference}[operation]
        try:
            return call(**args)
        except acoustic_history.SnapshotNotFound as error:
            raise AgentFailure('not_found', str(error)) from None
        except acoustic_history.AcousticHistoryError as error:
            raise AgentFailure('invalid_request', str(error)) from None
        except OSError:
            raise AgentFailure('storage_invalid', 'Private acoustic history unavailable') from None

    def _fleet(self, operation, args):
        """Inventory, dry-run plans and the rollout log. No target is contacted and no bundle is imported."""
        call = {'fleet.targets': self.fleet.list_targets, 'fleet.upsert_target': self.fleet.upsert_target,
                'fleet.delete_target': self.fleet.delete_target, 'fleet.plan_sync': self.fleet.plan_bundle_sync,
                'fleet.history': self.fleet.list_sync_history,
                'fleet.record_sync': self.fleet.record_sync_event}[operation]
        try:
            return call(**args)
        except fleet_profiles.TargetNotFound as error:
            raise AgentFailure('not_found', str(error)) from None
        except fleet_profiles.FleetProfileError as error:
            raise AgentFailure('invalid_request', str(error)) from None
        except OSError:
            raise AgentFailure('storage_invalid', 'Private fleet registry unavailable') from None

    def _routing(self, operation, args):
        """Stored routing rules. A change is saved at once; no scene is applied and no volume is set."""
        call = {'routing.list': self._routing_list, 'routing.get': self._routing_get,
                'routing.upsert': self._routing_save, 'routing.delete': self._routing_delete,
                'routing.simulate': self._routing_simulate, 'routing.apply_template': self._routing_template,
                'routing.templates': lambda: {'templates': source_routing.list_templates()},
                **dict.fromkeys(('routing.conflicts', 'routing.check_conflicts'),
                                lambda: source_routing.detect_conflicts(self.root))}[operation]
        try:
            return call(**args)
        except (source_routing.RoutingError, source_routing.RuleNotFound) as error:
            raise _refusal(error) from None
        except OSError:
            raise AgentFailure('storage_invalid', 'Private routing rules unavailable') from None

    def _routing_list(self):
        rules = source_routing.list_rules(self.root)
        return {**source_routing.detect_conflicts(self.root), 'max_rules': source_routing.MAX_RULES, 'rules': rules,
                'warnings': source_routing.scene_warnings(self.root, rules)}

    def _routing_get(self, rule_id=None, id=None):
        rule = source_routing.get_rule(self.root, rule_id or id)
        if rule is None:
            raise source_routing.RuleNotFound('rule', rule_id or id)
        return {'rule': rule, 'warnings': source_routing.scene_warnings(self.root, [rule])}

    def _routing_save(self, rule):
        saved, created = source_routing._save(self.root, rule)
        return {'created': created, 'rule': saved, 'warnings': source_routing.scene_warnings(self.root, [saved])}

    def _routing_delete(self, rule_id=None, id=None):
        rule = source_routing.delete_rule(self.root, rule_id or id)
        return {'deleted': True, 'rule_id': rule['id'], 'rule': rule}

    def _routing_simulate(self, source, timestamp=None, day=None, time=None, merge_safety_caps=True):
        if timestamp is not None:
            if day is not None or time is not None:
                raise AgentFailure('invalid_request', 'Give either timestamp, or day and time')
            time = _moment(timestamp)
        return source_routing.evaluate_source(self.root, source, time, day, merge_safety_caps)

    def _routing_template(self, template_id, overrides=None, replace=True):
        rule = source_routing.from_template(template_id, overrides)
        # The application lock keeps other operations out between this check and the save.
        if not replace and source_routing.get_rule(self.root, rule['id']) is not None:
            raise AgentFailure('already_exists', f"There is already a rule {rule['id']}; it was left as it is",
                               ['Set overrides.id to another id, or leave replace out'])
        return {'template_id': template_id, **self._routing_save(rule)}

    def _target(self, operation, args):
        """Target curves and cut-only plans. A curve is saved at once; a plan is returned, never applied."""
        call = {'target.list': self._target_list, 'target.get': self._target_get, 'target.upsert': self._target_save,
                'target.delete': self._target_delete, 'target.synthesize': self._target_plan}[operation]
        try:
            return call(**args)
        except target_curves.TargetCurveError as error:
            raise _refusal(error) from None
        except OSError:
            raise AgentFailure('storage_invalid', 'Private target curves unavailable') from None

    def _target_list(self):
        curves = target_curves.list_curves(self.root)
        builtin = len(target_curves.BUILTIN_CURVES)
        return {'builtin_count': builtin, 'custom_count': len(curves) - builtin,
                'max_custom': target_curves.MAX_CURVES, 'curves': curves}

    def _target_get(self, curve_id=None, id=None):
        curve = target_curves.resolve_target_curve(curve_id or id, self.root)
        return {'curve': {**curve, 'builtin': curve['id'] in target_curves.BUILTIN_IDS}}

    def _target_save(self, curve):
        saved, created = target_curves._save(self.root, curve)
        return {'created': created, 'curve': {**saved, 'builtin': False}}

    def _target_delete(self, curve_id=None, id=None):
        curve = target_curves.delete_curve(self.root, curve_id or id)
        return {'deleted': True, 'curve_id': curve['id'], 'curve': {**curve, 'builtin': False}}

    def _target_plan(self, measurement, target_curve=None, target_id=None, **options):
        # The limits that the schema leaves out, refused like every other invalid argument.
        if (target_curve is None) == (target_id is None) \
                or 'bands' in measurement and len(measurement['bands']) < 3 \
                or target_curve is not None and len(target_curve['points']) < 2:
            raise ValueError('Invalid agent operation arguments')
        freqs, levels = target_curves.load_measurement(measurement)
        plan = target_curves.synthesize_cut_only_peq(
            freqs, levels, target_id if target_curve is None else target_curve, state_dir=self.root, **options)
        # Peaking cuts only: nothing that could replace a limiter or a high-pass, or raise a level.
        floor = options.get('tweeter_floor_hz', 0)
        for entry in plan['camilladsp_filters']:
            values = entry['parameters']
            if (entry['type'], values['type']) != ('Biquad', 'Peaking') or not values['gain'] <= 0 \
                    or not values['freq'] >= floor:
                raise AgentFailure('safety_violation', 'A filter broke a safety limit; no plan was made')
        plan['safety_checks']['limiter_preserved'] = True
        return {'applied': False, **plan}

    def _audit(self, operation, args):
        """The share-safe audit of the state directory. It reads the state files and changes none of them."""
        report = audit_report.generate_audit_report(self.root, clock=self.clock)
        markdown = report.pop('markdown')
        checked = report['domains']['sanitization']
        if checked['share_safe'] is not True or not audit_report.is_share_safe(report, markdown):
            raise AgentFailure('report_not_share_safe', 'The report may hold a private value, so it was withheld',
                               ['Rename stored records that hold addresses, host names or credentials'])
        result = {'share_safe': True, 'redactions_applied': checked['redactions_applied'],
                  'status': report['status'], 'score': report['score']}
        if operation == 'audit.export':
            return {**result, **self._audit_export(report, markdown, **args)}
        return {**result, 'report': report, **({'markdown': markdown} if args.get('include_markdown', True) else {})}

    def _audit_export(self, report, markdown, format='both', filename=None, overwrite=False):
        stem = filename or time.strftime('audit-report-%Y%m%dT%H%M%SZ', time.gmtime(self.clock()))
        documents = {}
        if format != 'markdown':
            documents[stem + '.json'] = (json.dumps(report, indent=2, allow_nan=False) + '\n').encode()
        if format != 'json':
            documents[stem + '.md'] = markdown.encode()
        try:
            # Opened without following a link, and refused unless it is private. Files get mode 0600.
            with private_records.directory(self.root, AUDIT_DIRECTORY) as fd:
                for name in documents:  # all of them before the first write
                    try:
                        private_records.check(os.stat(name, dir_fd=fd, follow_symlinks=False))
                    except FileNotFoundError:
                        continue
                    if not overwrite:
                        raise AgentFailure('already_exists', f'There is already a report {name}; it was left as it is',
                                           ['Choose another filename, or set overwrite'])
                if len({*os.listdir(fd), *documents}) > MAX_AUDIT_FILES:
                    raise AgentFailure('storage_limit', f'There are already {MAX_AUDIT_FILES} report files',
                                       [f'Remove old files from {AUDIT_DIRECTORY} in the state directory'])
                for name, data in documents.items():
                    private_records.write(fd, name, data)
        except (OSError, ValueError):
            raise AgentFailure('storage_invalid', 'Private audit report storage unavailable') from None
        return {'directory': AUDIT_DIRECTORY,
                'files': [{'name': name, 'bytes': len(data)} for name, data in documents.items()]}

    def _crossover(self, operation, args):
        """Crossover advice and checks. A plan is computed and returned; nothing is stored or applied."""
        call = {'crossover.topologies': self._crossover_topologies, 'crossover.design': self._crossover_design,
                'crossover.audit': _audit_crossover}[operation]
        try:
            return call(**args)
        except (ValueError, TypeError) as error:  # the messages of crossover_advisor hold no private value
            raise AgentFailure('invalid_request', str(error)) from None

    @staticmethod
    def _crossover_topologies():
        advisor = crossover_advisor
        return {
            'topologies': [{
                'id': name, 'channels': {band: list(sides) for band, sides in advisor.CHANNELS[name].items()},
                'crossovers': [key for key, group in (('main_sub_hz', advisor.SUB_TOPOLOGIES),
                                                      ('tweeter_hz', advisor.BIAMP_TOPOLOGIES)) if name in group]}
                for name in advisor.TOPOLOGIES],
            'slopes': [{'id': name, 'family': family, 'order': order, 'db_per_octave': 6 * order}
                       for name, (family, order) in advisor.SLOPES.items()],
            'driver_presets': [dict(preset) for preset in advisor.DRIVER_PRESETS.values()],
            'defaults': {'drivers': dict(advisor.ROLE_DEFAULT), 'slope': 'LR4',
                         'main_sub_hz': advisor.DEFAULT_MAIN_SUB_HZ, 'sample_rate_hz': advisor.DEFAULT_SAMPLE_RATE_HZ},
            'safety_bounds': {
                'tweeter_hpf_floor_hz': advisor.TWEETER_HPF_FLOOR_HZ, 'tweeter_fs_factor': advisor.TWEETER_FS_FACTOR,
                'tweeter_hpf_max_hz': advisor.TWEETER_HPF_MAX_HZ,
                'min_tweeter_slope_db_per_octave': advisor.MIN_TWEETER_SLOPE_DB,
                'max_trim_db': 0.0, 'min_stored_trim_db': advisor.TRIM_FLOOR_DB,
                'min_delay_ms': 0.0, 'max_stored_delay_ms': advisor.MAX_STORED_DELAY_MS,
                'ported_sub_subsonic_hpf': {'port_tuning_factor': advisor.SUBSONIC_FACTOR,
                                            'slope': f'BW{advisor.SUBSONIC_ORDER}'},
                'limiter_required': True, 'measurement_ceiling_dbfs': advisor.MEASUREMENT_CEILING_DBFS,
                'identify_ceiling_dbfs': advisor.IDENTIFY_CEILING_DBFS, 'max_play_minutes': advisor.MAX_PLAY_MINUTES}}

    @staticmethod
    def _crossover_design(topology, main_distance_m=None, sub_distance_m=None, speed_of_sound_mps=None,
                          measured_phase_diff_deg=None, **options):
        if (main_distance_m is None) != (sub_distance_m is None):
            raise ValueError('main_distance_m and sub_distance_m must be given together')
        if main_distance_m is None and (speed_of_sound_mps, measured_phase_diff_deg) != (None, None):
            raise ValueError('speed_of_sound_mps and measured_phase_diff_deg need main_distance_m and sub_distance_m')
        if main_distance_m is not None and topology not in crossover_advisor.SUB_TOPOLOGIES:
            raise ValueError(f'topology {topology} has no separate sub output; leave out the distances')
        plan = crossover_advisor.advise_crossover(topology, **options)
        alignment = None
        if main_distance_m is not None:
            speed = {} if speed_of_sound_mps is None else {'speed_of_sound_mps': speed_of_sound_mps}
            alignment = crossover_advisor.advise_subwoofer_alignment(
                main_distance_m, sub_distance_m, plan['crossovers']['main_sub_hz'],
                measured_phase_diff_deg=measured_phase_diff_deg, **speed)
        filters = plan['camilladsp_filters']
        polarity = {band: 'inverted' if filters[band + '_trim']['parameters']['inverted'] else 'normal'
                    for band in plan['bands']}
        plan = {'applied': False, **plan, 'polarity': polarity, 'sub_alignment': alignment}
        audit = _audit_crossover(plan)
        if not audit['safe']:
            raise AgentFailure('safety_violation', 'The plan broke a safety limit; no plan was made')
        return {**plan, 'audit': audit}

    def _room(self, operation, args):
        """Predictions from distances, and the probable cause of measured peaks and dips. Nothing is stored,
        played or applied."""
        call = {'room.modes': self._room_modes, 'room.sbir': self._room_sbir,
                'room.classify': self._room_classify}[operation]
        try:
            return call(**args)
        except (ValueError, TypeError) as error:  # RoomAcousticsError is a ValueError
            raise AgentFailure('invalid_request', str(error)) from None

    @staticmethod
    def _room_modes(length_m, width_m, height_m, include_placement=None, max_freq_hz=None, rt60_s=None,
                    speed_of_sound_mps=None, **placement):
        room = (length_m, width_m, height_m)
        speed = {} if speed_of_sound_mps is None else {'speed_of_sound_mps': speed_of_sound_mps}
        limit = {} if max_freq_hz is None else {'max_freq_hz': max_freq_hz}
        if include_placement is False and placement:
            raise ValueError('include_placement is false; leave out ' + ', '.join(sorted(placement)))
        report = room_acoustics.analyze_room_modes(*room, rt60_s=rt60_s, **limit, **speed)
        advice = None
        if include_placement or placement:
            advice = room_acoustics.recommend_placement(*room, **placement, **speed)
        return {**report, 'placement': advice}

    @staticmethod
    def _room_sbir(**args):
        report = room_acoustics.analyze_sbir(**args)
        return {**report, 'repositioning': _reposition(report)}

    @staticmethod
    def _room_classify(measurement, length_m=None, width_m=None, height_m=None, max_freq_hz=None, rt60_s=None,
                       front_wall_m=None, side_wall_m=None, floor_m=None, ceiling_m=None, speed_of_sound_mps=None,
                       **thresholds):
        room, walls = (length_m, width_m, height_m), (front_wall_m, side_wall_m, floor_m, ceiling_m)
        speed = {} if speed_of_sound_mps is None else {'speed_of_sound_mps': speed_of_sound_mps}
        room_analysis = sbir_analysis = None
        if None not in room:
            limit = {} if max_freq_hz is None else {'max_freq_hz': max_freq_hz}
            room_analysis = room_acoustics.analyze_room_modes(*room, rt60_s=rt60_s, **limit, **speed)
        elif any(value is not None for value in (*room, max_freq_hz, rt60_s)):
            raise ValueError('length_m, width_m and height_m must be given together, also for max_freq_hz and rt60_s')
        if front_wall_m is not None:
            sbir_analysis = room_acoustics.analyze_sbir(*walls, **speed)
        elif any(value is not None for value in walls):
            raise ValueError('side_wall_m, floor_m and ceiling_m need front_wall_m')
        if speed and room_analysis is None and sbir_analysis is None:
            raise ValueError('speed_of_sound_mps needs the room dimensions or front_wall_m')
        report = room_acoustics.classify_measurement_features(
            measurement, room_analysis=room_analysis, sbir_analysis=sbir_analysis, **thresholds)
        cuts, nulls = [], []
        for feature in report['features']:
            entry = {key: feature[key] for key in ('frequency_hz', 'relative_db', 'classification', 'action')}
            if feature['kind'] == 'dip':
                # Whatever the cause, a dip is never a candidate for EQ.
                if feature['do_not_boost'] is not True or feature['action'] not in (
                        'reposition_only', 'investigate_or_reposition'):
                    raise AgentFailure('safety_violation', 'A dip had an unsafe action; no result was made')
                nulls.append({**entry, 'do_not_boost': True})
            elif feature['action'] == 'cut_only_peq_candidate':
                cuts.append({**entry, 'max_gain_db': 0.0})
        return {**report, 'cut_only_candidates': cuts, 'do_not_boost': nulls}

    def _decay(self, operation, args):
        """Reverberation, its change, and what to do in the room. Nothing is stored, played or applied."""
        call = {'decay.analyze': self._decay_analyze, 'decay.compare': room_decay.compare_decay_profiles,
                'decay.treatment': self._decay_treatment}[operation]
        try:
            return call(**args)
        except (ValueError, TypeError) as error:  # RoomDecayError is a ValueError
            raise AgentFailure('invalid_request', str(error)) from None

    @staticmethod
    def _decay_analyze(length_m=None, width_m=None, height_m=None, surface=None,
                       room_type=room_decay.DEFAULT_ROOM_TYPE, **measured):
        data = _decay_input(**measured)
        if data is None:
            return room_decay.estimate_room_decay(length_m, width_m, height_m, surface=surface, room_type=room_type)
        if any(value is not None for value in (length_m, width_m, height_m, surface)):
            raise ValueError('Give either a measurement or the room dimensions with their surface, not both')
        return room_decay.load_profile(data, room_type=room_type)

    @staticmethod
    def _decay_treatment(profile=None, length_m=None, width_m=None, height_m=None, surface=None, room_type=None,
                         **measured):
        data = _decay_input(**measured)
        if profile is not None and data is not None:
            raise ValueError('Give either profile, or samples or bands')
        advice = room_decay.recommend_treatments(profile if data is None else data, length_m=length_m, width_m=width_m,
                                                 height_m=height_m, surface=surface, room_type=room_type)
        # Decay is fixed in the room: at most a cut, whatever is wrong.
        gains = [advice['max_recommended_eq_gain_db'], *(gain for cut in advice['dsp_cut_only_candidates']
                                                         for gain in (cut['max_gain_db'], *cut['suggested_gain_db']))]
        if not all(gain <= 0 for gain in gains) \
                or any(item['eq_can_fix'] is not False for item in advice['physical_treatment_required']):
            raise AgentFailure('safety_violation', 'The advice broke a safety limit; no advice was made')
        return {'applied': False, **advice, 'safety_checks': {'cut_only_verified': True, 'max_eq_gain_db': max(gains)}}

    def _multisub(self, operation, args):
        """Alignment of 2 to 4 subwoofers. Everything is computed from the arguments; nothing is stored or applied."""
        call = {'multisub.optimize': self._multisub_optimize, 'multisub.simulate': self._multisub_simulate,
                'multisub.audit': self._multisub_audit}[operation]
        try:
            return call(**args)
        except multisub_optimizer.MultisubError as error:
            raise _refusal(error) from None

    @staticmethod
    def _multisub_system(responses=None, **room):
        """The measured responses, or those calculated for the room."""
        if (responses is None) == (not room):
            raise multisub_optimizer.MultisubError(
                'Give either responses, or a room: preset, or dimensions_m with subs_m and seats_m')
        return multisub_optimizer.generate_synthetic_room_responses(**room) if responses is None else responses

    def _multisub_optimize(self, max_peq=0, ported_tuning_hz=None,
                           sample_rate_hz=multisub_optimizer.DEFAULT_SAMPLE_RATE_HZ, **system):
        plan = multisub_optimizer.optimize_multisub(self._multisub_system(**system), max_peq=max_peq,
                                                    ported_tuning_hz=ported_tuning_hz, sample_rate_hz=sample_rate_hz)
        subs = plan['subwoofers']
        bands = [band for group in (plan['shared_peq'], *(sub['peq'] for sub in subs)) for band in group]
        return _verified(plan, plan['safety']['safe']
                         and all(sub['polarity'] in multisub_optimizer.POLARITIES for sub in subs)
                         and all(sub['subsonic_hpf'] for sub in subs if sub['port_tuning_hz'] is not None),
                         [sub['trim_db'] for sub in subs] + [band['gain_db'] for band in bands],
                         [sub['delay_ms'] for sub in subs], multisub_optimizer.DELAY_MS[1])

    def _multisub_simulate(self, alignment=None, shared_peq=None, sample_rate_hz=None, **system):
        """An alignment outside the safety limits is refused, not simulated."""
        result = multisub_optimizer.simulate_multisub_response(
            self._multisub_system(**system), alignment, shared_peq=shared_peq, sample_rate_hz=sample_rate_hz)
        return {'applied': False, 'aligned': alignment is not None or bool(shared_peq), **result}

    @staticmethod
    def _multisub_audit(plan, ported_tuning_hz=None):  # an unsafe plan is a result here, not a refusal
        report = multisub_optimizer.audit_multisub_plan(plan, ported_tuning_hz=ported_tuning_hz)
        return {'applied': False, 'status': 'pass' if report.pop('ok') else 'fail', **report}

    @staticmethod
    def _loudness(operation, args):
        """Cut-only loudness compensation and the headroom for it. Nothing is stored, played or applied."""
        try:
            if operation == 'loudness.contour':
                contour = loudness_planner.compute_cut_only_loudness_curve(**args)
                return _verified(contour, True, _loudness_cuts(contour))
            if operation == 'loudness.budget':
                budget = loudness_planner.compute_spl_budget(**args)
                return _verified(budget, True, _budget_levels(budget))
            plan = loudness_planner.plan_safe_listening(**args)
        except loudness_planner.LoudnessError as error:
            raise _refusal(error) from None
        # A target that the system cannot reach is a result, with what to change in the guidance. Anything else that
        # the audit finds is a broken plan.
        broken = [name for name, passed in plan['safety']['checks'].items()
                  if not passed and name not in ('headroom', 'clipping', 'thermal')]
        return _verified(plan, not broken, _loudness_cuts(plan['loudness']) + _budget_levels(plan['budget']))

    @staticmethod
    def _sync(operation, args):
        """Delays that make 2 to 16 zones sound at the same time. Nothing is stored, played or applied."""
        if operation == 'sync.audit':  # a plan that fails is a result here, not a refusal
            report = zone_sync.audit_zone_sync_plan(**args)
            return {'status': 'pass' if report.pop('ok') else 'fail', **report}
        try:
            plan = (zone_sync.plan_zone_sync if operation == 'sync.plan' else zone_sync.calibrate_zone_offsets)(**args)
        except zone_sync.ZoneSyncError as error:
            raise _refusal(error) from None
        return _verified(plan, plan['safety']['passed'], [plan['max_gain_db']],
                         [zone['compensation_delay_ms'] for zone in plan['zones']], zone_sync.MAX_DELAY_MS)

    @staticmethod
    def _gain_staging(operation, args):
        """The levels from a DAC to the listener, and its channels. Nothing is stored, played or applied."""
        if operation == 'gain_staging.audit':  # an unsafe plan is a result here, not a refusal
            report = gain_staging.audit_gain_staging_plan(**args)
            return {'applied': False, 'status': 'pass' if report.pop('ok') else 'fail', **report}
        analyze = operation == 'gain_staging.analyze'
        try:
            plan = (gain_staging.analyze_gain_staging if analyze else gain_staging.plan_channel_matrix)(**args)
        except gain_staging.GainStagingError as error:
            raise _refusal(error) from None
        # A DAC that overdrives the amplifier is a result, with what to change in the recommendations. Anything else
        # that the audit finds is a broken plan.
        broken = [check['name'] for check in gain_staging.audit_gain_staging_plan(plan)['checks']
                  if not check['ok'] and not (analyze and check['name'] == 'amp_clipping')]
        return _verified(plan, not broken, _staging_cuts(plan) if analyze else _matrix_cuts(plan))

    @staticmethod
    def _calibration_text(text):
        """The contents of a calibration file. A path is only text too: no file is ever opened."""
        if len(text) > MAX_CALIBRATION_CHARS or any(len(line) > MAX_CALIBRATION_LINE for line in text.splitlines()):
            raise measurement_qa.MeasurementQAError(
                f'calibration_text: must have at most {MAX_CALIBRATION_CHARS} characters, and {MAX_CALIBRATION_LINE} '
                'in a line')
        return text

    def _mic_check(self, operation, args):
        """Checks of a calibration and of sweeps that were measured before. Nothing is read, played or recorded.
        What fails a check is a result, not a refusal."""
        call = {'mic_check.calibration': self._mic_calibration, 'mic_check.sweep': measurement_qa.audit_sweep_quality,
                'mic_check.session': self._mic_session}[operation]
        try:
            return _verified(call(**args), True)
        except measurement_qa.MeasurementQAError as error:
            raise _refusal(error) from None

    def _mic_calibration(self, calibration_text=None, points=None, expected_orientation=None):
        if (calibration_text is None) == (points is None):
            raise measurement_qa.MeasurementQAError('Give either calibration_text or points')
        return measurement_qa.audit_calibration_file(
            self._calibration_text(calibration_text) if points is None else points,
            expected_orientation=expected_orientation)

    def _mic_session(self, sweeps, calibration_text=None, calibration_report=None):
        if calibration_text is not None:
            if calibration_report is not None:
                raise measurement_qa.MeasurementQAError('Give either calibration_text or calibration_report')
            calibration_report = self._calibration_text(calibration_text)
        return measurement_qa.audit_measurement_session(sweeps, calibration_report=calibration_report)

    @staticmethod
    def _amp_match(operation, args):
        """The load, power and cable of an amplifier channel. Nothing is stored, played or applied.
        A system that does not fit is a result with the verdict fail, not a refusal."""
        call = {'amp_match.evaluate': amp_matching.evaluate_amp_matching,
                'amp_match.cable_loss': amp_matching.calculate_cable_loss,
                'amp_match.audit': amp_matching.audit_amp_matching_plan}[operation]
        try:
            return _verified(call(**args), True)
        except amp_matching.AmpMatchingError as error:
            raise _refusal(error) from None

    @staticmethod
    def _treatment(operation, args):
        """Absorbers and the reverberation of a room. Nothing is stored, played or applied.
        An unsafe treatment is a result with the verdict fail, not a refusal."""
        call = {'treatment.porous': treatment_planner.calculate_porous_absorption,
                'treatment.plan': treatment_planner.plan_room_treatment,
                'treatment.audit': treatment_planner.audit_treatment_plan}[operation]
        try:
            return _verified(call(**args), True)
        except treatment_planner.TreatmentPlannerError as error:
            raise _refusal(error) from None

    @staticmethod
    def _dsp_lint(operation, args):
        """The safety and the response of CamillaDSP configurations. Nothing is stored, played or applied.
        An unsafe configuration is a result with the verdict fail, not a refusal."""
        call = {'dsp_lint.check': dsp_linter.lint_dsp_config,
                'dsp_lint.chain_response': dsp_linter.analyze_chain_response,
                'dsp_lint.diff': dsp_linter.diff_dsp_configs}[operation]
        try:
            report = call(**args)
        except dsp_linter.DspLinterError as error:
            raise _refusal(error) from None
        return _verified(report, report.get('live_sound_changed') is False)

    @staticmethod
    def _coverage(operation, args):
        """Where aimed speakers can be heard. Nothing is stored, played or applied.
        An unsafe or unsuitable layout is a result with the verdict fail, not a refusal."""
        try:
            if operation == 'coverage.audit_plan':
                report = coverage_advisor.audit_coverage_plan(args['plan'])
            else:
                report = {'coverage.evaluate': coverage_advisor.evaluate_coverage,
                          'coverage.coverage_map': coverage_advisor.build_coverage_map}[operation](args)
        except coverage_advisor.CoverageAdvisorError as error:
            raise _refusal(error) from None
        delays = [item['delay_fill_ms'] for item in report.get('adjustments', ()) if item['delay_fill_ms'] is not None]
        return _verified(report, report.get('live_sound_changed') is False, [report.get('max_recommended_gain_db', 0)],
                         delays, coverage_advisor.DELAY_MS[1])

    @staticmethod
    def _imaging(operation, args):
        """Early reflections and stereo symmetry at the seat. Nothing is stored, played or applied.
        A plan that the audit cannot confirm is a result with ok false, not a refusal."""
        try:
            if operation == 'imaging.audit_plan':
                report = imaging_advisor.audit_imaging_plan(args['plan'])
            else:
                report = {'imaging.early_reflections': imaging_advisor.analyze_early_reflections,
                          'imaging.stereo_symmetry': imaging_advisor.evaluate_stereo_symmetry}[operation](args)
        except imaging_advisor.ImagingAdvisorError as error:
            raise _refusal(error) from None
        # The size of the room is the only limit of a delay.
        return _verified(report, report.get('live_sound_changed') is False,
                         report.get('recommended_trim_db', {}).values(),
                         report.get('recommended_delay_ms', {}).values(), float('inf'))

    @staticmethod
    def _phase(operation, args):
        """Polarity, summation and group delay. Nothing is stored, played or applied.
        Bad input is refused; a plan that the audit cannot confirm is a result with ok false."""
        if operation == 'phase.audit_plan':
            report = phase_advisor.audit_phase_plan(args['plan'])
        else:
            report = {'phase.polarity_summation': phase_advisor.evaluate_polarity_and_summation,
                      'phase.group_delay': phase_advisor.analyze_group_delay}[operation](args)
            if report.get('ok') is not True:
                raise AgentFailure('invalid_request',
                                   '; '.join(report.get('errors') or ['The input was not evaluated']))
        advice = report.get('recommended', {})
        return _verified(report, report.get('live_sound_changed') is False,
                         [part.get('max_eq_gain_db', 0) for part in (report, advice)],
                         [advice.get('delay_adjust_ms', 0)], phase_advisor.MAX_ADJUST_MS)

    @staticmethod
    def _profile_diff(operation, args):
        """What differs between two profiles and how to change over. Nothing is stored, played or applied.
        A lost protection is a result with the status fail, not a refusal."""
        call = {'profile_diff.diff': profile_diff_advisor.diff_audio_profiles,
                'profile_diff.migration_plan': profile_diff_advisor.plan_safe_migration,
                'profile_diff.audit': profile_diff_advisor.audit_profile_diff}[operation]
        try:
            report = call(args)
        except profile_diff_advisor.ProfileDiffAdvisorError as error:
            raise _refusal(error) from None
        # Only the steps are advice: a diff also shows the boosts of the profiles it was given.
        bands = [band['gain_db'] for step in report.get('steps', ()) for change in step['changes']
                 if change['field'] == 'peq_bands' for band in change['after'] or ()]
        return _verified(report, report.get('live_sound_changed') is False, bands)

    @staticmethod
    def _power(operation, args):
        """Circuit load, switching order and causes of hum. Nothing is stored, switched or applied.
        An unsafe circuit, fix or plan is a result with safe false, not a refusal."""
        call = {'power.circuit_budget': power_grounding_advisor.evaluate_circuit_budget,
                'power.ground_loop': power_grounding_advisor.diagnose_ground_loop,
                'power.audit_plan': power_grounding_advisor.audit_power_plan}[operation]
        try:
            report = call(**args)
        except power_grounding_advisor.PowerGroundingError as error:
            raise _refusal(error) from None
        # Whatever was asked, the advice must not lift the safety earth or bypass ground-fault protection.
        hazardous = any(map(power_grounding_advisor.screen_action, report.get('recommendations', ())))
        return _verified(report, report.get('live_sound_changed') is False and not hazardous)

    @staticmethod
    def _noise_floor(operation, args):
        """Background noise and the daily noise dose. Nothing is stored, played or applied.
        Too much noise is a result with ok false, not a refusal."""
        try:
            if operation == 'noise_floor.audit_plan':
                report = noise_floor_advisor.audit_noise_plan(args['plan'])
            else:
                report = {'noise_floor.evaluate': noise_floor_advisor.evaluate_noise_floor,
                          'noise_floor.session_exposure': noise_floor_advisor.compute_session_exposure}[operation](args)
        except noise_floor_advisor.NoiseFloorAdvisorError as error:
            raise _refusal(error) from None
        return _verified(report, report.get('live_sound_changed') is False,
                         [part.get('recommended_trim_db', 0) for part in (report, *report.get('segments', ()))])

    @staticmethod
    def _enclosure(operation, args):
        """Sealed and ported cabinets. Nothing is stored, played or applied.
        An unsafe cabinet or plan is a result with safe false, not a refusal."""
        call = {'enclosure.design': enclosure_advisor.design_enclosure,
                'enclosure.compare': enclosure_advisor.compare_enclosures,
                'enclosure.audit_plan': enclosure_advisor.audit_enclosure_plan}[operation]
        try:
            report = call(**args)
        except enclosure_advisor.EnclosureAdvisorError as error:
            raise _refusal(error) from None
        # A ported design always comes with its subsonic high-pass filter.
        unprotected = any(part.get('alignment') == 'ported' and part.get('subsonic_hpf_hz') is None
                          for part in (report, *report.get('candidates', ())))
        return _verified(report, report.get('live_sound_changed') is False and not unprotected)

    @staticmethod
    def _bom(operation, args):
        """Whether hardware fits together and what it costs. Nothing is stored, bought, played or applied.
        Gear that does not fit or a budget that fails is a result with ok false, not a refusal."""
        try:
            if operation == 'bom.audit_plan':
                report = bom_advisor.audit_bom_plan(args['plan'])
            else:
                report = {'bom.validate_signal_chain': bom_advisor.validate_signal_chain,
                          'bom.evaluate_budget': bom_advisor.evaluate_bom_budget}[operation](args)
        except bom_advisor.BomAdvisorError as error:
            raise _refusal(error) from None
        return _verified(report, report.get('applied') is False and report.get('live_sound_changed') is False)

    @staticmethod
    def _listening_test(operation, args):
        """Blind listening tests: levels, plan and answers. Nothing is stored, played or applied.
        Levels too far apart or an unsafe session is a result with ok false, not a refusal."""
        try:
            if operation == 'listening_test.audit':
                report = listening_test_advisor.audit_listening_test(args['plan'])
            else:
                report = {'listening_test.level_match': listening_test_advisor.compute_level_match,
                          'listening_test.plan': listening_test_advisor.plan_listening_test,
                          'listening_test.evaluate': listening_test_advisor.evaluate_listening_results,
                          }[operation](**args)
        except listening_test_advisor.ListeningTestAdvisorError as error:
            raise _refusal(error) from None
        # A plan has a whole level match inside, whose flags and trims count as well.
        parts = [part for part in (report, report.get('level_match')) if part is not None]
        unchanged = all(part.get(flag) is False for part in parts for flag in ('applied', 'live_sound_changed'))
        return _verified(report, unchanged, _values_of(report, 'trim_db'))

    @staticmethod
    def _maintenance(operation, args):
        """What drifted from the baseline and which maintenance task is due. Nothing is stored, played or applied.
        A drift or a safety task that needs action is a result with ok false, not a refusal."""
        try:
            if operation == 'maintenance.audit_plan':
                report = maintenance_advisor.audit_maintenance_plan(args['plan'])
            else:
                report = {'maintenance.evaluate_drift': maintenance_advisor.assess_acoustic_drift,
                          'maintenance.plan_schedule': maintenance_advisor.plan_maintenance_schedule}[operation](args)
        except maintenance_advisor.MaintenanceAdvisorError as error:
            raise _refusal(error) from None
        return _verified(report, report.get('applied') is False and report.get('live_sound_changed') is False)

    @staticmethod
    def _rack_thermal(operation, args):
        """The heat of a rack and the ventilation of its cabinet. Nothing is stored, played or applied, and no fan is
        switched. A rack that gets too hot is a result with ok false, not a refusal."""
        try:
            if operation == 'rack_thermal.audit_plan':
                report = rack_thermal_advisor.audit_rack_thermal_plan(args['plan'])
            else:
                report = {'rack_thermal.evaluate_heat_load': rack_thermal_advisor.evaluate_rack_heat_load,
                          'rack_thermal.plan_ventilation': rack_thermal_advisor.plan_cabinet_ventilation,
                          }[operation](args)
        except rack_thermal_advisor.RackThermalAdvisorError as error:
            raise _refusal(error) from None
        return _verified(report, report.get('applied') is False and report.get('live_sound_changed') is False)

    @staticmethod
    def _environment(operation, args):
        """What the climate does to sound and equipment. Nothing is stored, played or applied.
        A climate in which the equipment must stay off is a result with ok false, not a refusal."""
        try:
            if operation == 'environment.audit_plan':
                report = environment_advisor.audit_environment_plan(args['plan'])
            else:
                report = {'environment.compute_air_acoustics': environment_advisor.compute_air_acoustics,
                          'environment.evaluate': environment_advisor.evaluate_environment,
                          'environment.compare_seasons': environment_advisor.compare_seasons}[operation](args)
        except environment_advisor.EnvironmentAdvisorError as error:
            raise _refusal(error) from None
        # A comparison has the trims of each season inside.
        trims = [trim for name in ('recommended_trim_db', 'cold_trim_db', 'thermal_trim_db')
                 for trim in _values_of(report, name)]
        return _verified(report, report.get('applied') is False and report.get('live_sound_changed') is False, trims)

    @staticmethod
    def _cabling(operation, args):
        """What a speaker or signal cable costs, and whether it suits the run. Nothing is stored, played or applied.
        A cable that must not be used as it is is a result with ok false, not a refusal."""
        try:
            if operation == 'cabling.audit_plan':
                report = cabling_advisor.audit_cabling_plan(args['plan'])
            else:
                report = {'cabling.evaluate_speaker_run': cabling_advisor.evaluate_speaker_run,
                          'cabling.evaluate_interconnect_run': cabling_advisor.evaluate_interconnect_run,
                          }[operation](args)
        except cabling_advisor.CablingAdvisorError as error:
            raise _refusal(error) from None
        return _verified(report, report.get('applied') is False and report.get('live_sound_changed') is False)

    def _schedule(self, operation, args, application):
        """Quiet hours and the stored sleep timer. A change is saved at once; no sound and no volume is changed."""
        # The same file as the schedule tools of the dashboard, which do not take the application lock: share the
        # store of a running application, whose own lock keeps a change of either from being lost.
        control = getattr(application, 'control', None)
        store, zone = getattr(control, 'schedules', None) or self.schedules, getattr(control, 'timezone', None)
        call = {'schedule.list': self._schedule_list, 'schedule.upsert': self._schedule_save,
                'schedule.evaluate': self._schedule_evaluate,
                'schedule.delete': lambda store, zone, id: {'deleted': True, 'id': id, 'rule': store.delete(id)},
                'sleep_timer.set': self._timer_set, 'sleep_timer.status': self._timer_status,
                'sleep_timer.clear': self._timer_clear}[operation]
        try:
            return call(store, **{'zone' if name == 'timezone' else name: value
                                  for name, value in {'zone': zone, **args}.items()})
        except CapabilityError as error:
            raise _refusal(error) from None

    def _local(self, now, zone=None):
        return playback_schedules.local_time(self.clock() if now is None else now, zone)

    def _schedule_list(self, store, zone, now=None):
        moment, data = self._local(now, zone), store.read()
        return {'rule_count': len(data['rules']), 'max_rules': playback_schedules.MAX_RULES, 'rules': data['rules'],
                'sleep_timer': playback_schedules.public_timer(data['sleep_timer'], moment.timestamp()),
                'timezone': zone or 'host_local'}

    def _schedule_save(self, store, zone, **fields):
        rule, notes = playback_schedules.create_rule(**fields), []
        if rule['scene_id'] is not None:
            listening_scenes.find(rule['scene_id'], () if rule['scene_id'] in listening_scenes.BUILTIN_IDS
                                  else self.scenes.read()['scenes'])
            if rule['action'] == 'stop_playback':
                notes.append('The scene is not used: this rule stops playback')
        elif rule['max_volume_pct'] is None and rule['action'] == 'cap_and_scene':
            notes.append('The rule has no effect: it has no max_volume_pct, no scene_id and does not stop playback')
        return {'created': store.save(rule), 'rule': rule, 'notes': notes}

    def _schedule_evaluate(self, store, zone, now=None):
        moment = self._local(now, zone)
        return {'applied': False, 'playback_started': False, 'evaluated_at': moment.isoformat(),
                'timezone': zone or 'host_local', **playback_schedules.evaluate(store.read(), moment)}

    def _timer_set(self, store, zone, now=None, **fields):
        present = self.clock()
        timer = playback_schedules.create_timer(present if now is None else self._local(now).timestamp(), **fields)
        # From a later start it would run longer than the play cap.
        if not timer['started_at'] <= present < timer['expires_at']:
            raise AgentFailure('invalid_request', 'now: the timer must have started already and not be over yet',
                               ['Leave now out to start the timer now'])
        previous = store.set_timer(timer)
        return {'replaced': previous is not None, 'sleep_timer': playback_schedules.public_timer(timer, present)}

    def _timer_status(self, store, zone, now=None):
        timer = playback_schedules.public_timer(store.read()['sleep_timer'], self._local(now).timestamp())
        return {'active': timer is not None and timer['active'], 'sleep_timer': timer,
                'max_duration_minutes': playback_schedules.MAX_TIMER_MINUTES}

    def _timer_clear(self, store, zone):
        removed = playback_schedules.public_timer(store.set_timer(None), self.clock())
        return {'cleared': removed is not None, 'was_active': removed is not None and removed['active'],
                'removed': removed}

    def _bundle(self, operation, args, application):
        """Portable bundles of the state directory. An import stores records; it applies and plays nothing."""
        try:
            if operation == 'bundle.export':
                return self._bundle_export(**args)
            if operation == 'bundle.inspect':  # an invalid bundle is a result here, not a refusal
                return self._bundle_inspect(args['bundle'])
            if operation == 'bundle.import':
                return self._bundle_import(application, **args)
            report = profile_bundles.diff_bundle(self.root, args['bundle'])
            if not report.pop('ok'):
                raise profile_bundles.BundleError(**report['error'])
            return {'applied': False, **report}
        except CapabilityError as error:  # BundleError is one
            raise _bundle_refusal(error, args.get('bundle')) from None
        except source_routing.RoutingError as error:  # of the lock on the directory
            raise _refusal(error) from None
        except (OSError, ValueError):
            raise AgentFailure('storage_invalid', 'Private state directory unavailable') from None

    def _bundle_export(self, name=None, bundle_name=None):
        if name is not None and bundle_name is not None:
            raise AgentFailure('invalid_request', 'name and bundle_name are the same argument; give one')
        report = profile_bundles.export_bundle(self.root, bundle_name if name is None else name, self.clock)
        if not report.pop('ok'):
            raise profile_bundles.BundleError(**report['error'])
        return report

    @staticmethod
    def _bundle_inspect(bundle):
        report = profile_bundles.validate_bundle(bundle)
        # A refused bundle can hold anything here: repeat only a harmless name and something that is a digest.
        name, digest = bundle.get('bundle_name'), bundle.get('digest')
        if not profile_bundles._text(name, 1, profile_bundles.MAX_NAME) or profile_bundles._host_values(name):
            name = None
        if not isinstance(digest, str) or not re.fullmatch(fleet_profiles.DIGEST_PATTERN, digest):
            digest = None
        return {'valid': report.pop('ok'), 'bundle_name': name, 'digest': digest, **report}

    def _bundle_import(self, application, bundle, mode='merge'):
        """The steps of profile_bundles.import_bundle, which cannot be called here: it takes application.lock
        itself, and would wait in vain for the caller of this operation, who holds that lock already."""
        engine, control = profile_bundles, getattr(application, 'control', None)
        document, _ = engine._checked(bundle)
        scenes = getattr(control, 'scenes', None) or self.scenes
        snapshots = getattr(control, 'snapshots', None)
        with engine._root(self.root) as fd, scenes.lock, snapshots.lock if snapshots else contextlib.nullcontext():
            if fd is None:
                raise engine._unsafe('The state directory')
            source_routing._lock(fd)  # keeps guided tuning and other programs out until the directory is closed
            state, record = engine._State(fd), None
            writes, changes, skipped, warnings = engine._plan(state, document['sections'], mode)
            if writes:
                record = engine._save_backup(fd, state, writes, 'import-' + mode)
                engine._guarded(fd, record, lambda: engine._apply(fd, writes))  # restores the files if it fails
        for change in changes.values():
            others = change.pop('others')
            change['removed'] = others if mode == 'replace' else []
        return {'changed': bool(writes), 'mode': mode, 'backup_id': record and record['backup_id'],
                'bundle_name': document['bundle_name'], 'digest': document['digest'], 'changes': changes,
                'skipped': skipped, 'files': sorted(writes), 'warnings': state.warnings + warnings,
                'playback_touched': False}

    def execute(self, operation, args, application):
        """Every operation except ``agent.run``. The caller holds the application lock."""
        if operation not in SCHEMAS or not _valid(operation, args):
            raise ValueError('Invalid agent operation arguments')
        if operation.startswith('acoustic.'):
            return self._acoustic(operation, args)
        if operation.startswith('fleet.'):
            return self._fleet(operation, args)
        if operation.startswith('routing.'):
            return self._routing(operation, args)
        if operation.startswith('target.'):
            return self._target(operation, args)
        if operation.startswith('audit.'):
            return self._audit(operation, args)
        if operation.startswith('crossover.'):
            return self._crossover(operation, args)
        if operation.startswith('room.'):
            return self._room(operation, args)
        if operation.startswith('decay.'):
            return self._decay(operation, args)
        if operation.startswith('multisub.'):
            return self._multisub(operation, args)
        if operation.startswith('loudness.'):
            return self._loudness(operation, args)
        if operation.startswith('sync.'):
            return self._sync(operation, args)
        if operation.startswith('gain_staging.'):
            return self._gain_staging(operation, args)
        if operation.startswith('mic_check.'):
            return self._mic_check(operation, args)
        if operation.startswith('amp_match.'):
            return self._amp_match(operation, args)
        if operation.startswith('treatment.'):
            return self._treatment(operation, args)
        if operation.startswith('dsp_lint.'):
            return self._dsp_lint(operation, args)
        if operation.startswith('coverage.'):
            return self._coverage(operation, args)
        if operation.startswith('imaging.'):
            return self._imaging(operation, args)
        if operation.startswith('phase.'):
            return self._phase(operation, args)
        if operation.startswith('profile_diff.'):
            return self._profile_diff(operation, args)
        if operation.startswith('power.'):
            return self._power(operation, args)
        if operation.startswith('noise_floor.'):
            return self._noise_floor(operation, args)
        if operation.startswith('enclosure.'):
            return self._enclosure(operation, args)
        if operation.startswith('bom.'):
            return self._bom(operation, args)
        if operation.startswith('listening_test.'):
            return self._listening_test(operation, args)
        if operation.startswith('maintenance.'):
            return self._maintenance(operation, args)
        if operation.startswith('rack_thermal.'):
            return self._rack_thermal(operation, args)
        if operation.startswith('environment.'):
            return self._environment(operation, args)
        if operation.startswith('cabling.'):
            return self._cabling(operation, args)
        if operation.startswith(('schedule.', 'sleep_timer.')):
            return self._schedule(operation, args, application)
        if operation.startswith('bundle.'):
            return self._bundle(operation, args, application)
        if operation == 'agent.status':
            return self.status()
        if operation == 'agent.context':
            return self.context()
        if operation in ('agent.config.get', 'agent.config.set'):
            return self._config(operation, args)
        if operation == 'agent.session.list':
            names = [name for name in os.listdir(self.fd) if re.fullmatch(r'[a-f0-9]{32}\.json', name)]
            if len(names) > MAX_SESSIONS:
                raise AgentFailure('storage_limit', 'Agent session limit reached')
            records = [self.read(name[:-5]) for name in names]
            return sorted([{**{k: v for k, v in self.view({**r, 'items': []}).items() if k not in ('items', 'runs')},
                            'item_count': len(r['items']),
                            **_statistics(r)} for r in records],
                          key=lambda r: (r['last_activity'], r['updated_at']), reverse=True)
        if operation == 'agent.session.create':
            if len(os.listdir(self.fd)) >= MAX_SESSIONS:
                raise AgentFailure('storage_limit', 'Agent session limit reached')
            if 'room_id' in args:
                # Caller already owns process lock; do not recurse into execute/flock.
                application.room_profiles.execute('rooms.get', {'id': args['room_id']}, application)
            now = time.time()
            return self.save(_upgrade({
                'id': uuid.uuid4().hex, 'version': 1, 'name': args.get('name', 'Conversation'),
                'room_id': args.get('room_id'), 'created_at': now, 'updated_at': now,
                'state': 'idle', 'items': [], 'runs': [], 'last_error': None}))
        if operation == 'agent.run':
            raise ValueError('agent.run must not run under the application lock')
        record = self.read(args['id'])
        if operation == 'agent.session.get':
            return self.view(record)
        if operation == 'agent.session.export':
            return self._export(record)
        if record['version'] != args['expected_version']:
            raise AgentFailure('version_conflict', 'Agent session changed; reload before editing')
        if operation == 'agent.session.delete':
            return self._delete(args['id'])
        if operation == 'agent.session.rename':
            title = agent_runtime.plain_text(args['title'], MAX_TITLE_CHARS)
            if not title:
                raise ValueError('A title needs visible text')
            # name is what older clients show. The state stays: a run may be active.
            record.update(title=title, title_source='custom', name=title, version=record['version'] + 1,
                          updated_at=time.time())
            return self.view(self.save(record))
        if operation == 'agent.session.clear':
            return self._clear(record)
        record.update(state='cancelled', version=record['version'] + 1, updated_at=time.time())
        return self.view(self.save(record))

    # ---- runs ------------------------------------------------------------------------------
    def cancel_active(self, identifier):
        """Ask the active run of a conversation to stop. Takes no application lock, so it never waits
        behind a tool. None when nothing runs."""
        with self.runs_lock:
            run = self.runs.get(identifier)
            if run is None:
                return None
            run.cancel.set()
        return self.view(self.read(identifier))

    def cancel_all(self):
        """Shutdown: stop every run and accept no new one."""
        with self.runs_lock:
            self.stopping = True
            for run in self.runs.values():
                run.cancel.set()

    def _begin(self, args, settings, run):
        record = self.read(args['id'])
        if record['version'] != args['expected_version']:
            raise AgentFailure('version_conflict', 'Agent session changed; reload before editing')
        if len(record['items']) > FULL_ITEMS or len(json.dumps(record)) > FULL_BYTES:
            raise AgentFailure('storage_limit', 'Conversation limit reached; start another session')
        with self.runs_lock:
            if self.stopping:
                raise AgentFailure('agent_busy', 'The dashboard is shutting down', ['Try again in a minute'])
            if run.session_id in self.runs or len(self.runs) >= MAX_ACTIVE_RUNS:
                raise AgentFailure('agent_busy', 'The agent is still working on an earlier message',
                                   ['Wait for it to finish, or cancel that run'])
            self.runs[run.session_id] = run
        try:  # counted here, so a run that fails before any reply counts too
            self.budget().begin(run.id, settings.local)
        except agent_guard.BudgetExhausted as error:
            raise AgentFailure('agent_budget_exhausted', error.message, error.requirements) from None
        except (OSError, ValueError):
            raise AgentFailure('storage_invalid', 'Private agent storage unavailable') from None
        _derive_title(record, args['message'])
        record['items'].append({'role': 'user', 'content': args['message'], 'created_at': time.time()})
        record.setdefault('runs', []).append({
            'id': run.id, 'state': 'running', 'created_at': time.time(), 'finished_at': None,
            'provider': settings.provider, 'model': settings.model, 'tool_calls': [], 'usage': None, 'error': None})
        del record['runs'][:-MAX_RUN_HISTORY]
        record.update(state='running', last_error=None, version=record['version'] + 1, updated_at=time.time())
        return self.save(record)

    def _finish(self, run, settings, items, loop, state, failure):
        if loop is not None and not settings.local:  # tokens of a local server cost nothing
            try:
                self.budget().add(run.id, sum(loop.usage.values()))
            except (OSError, ValueError):
                pass  # the conversation is still saved; the next run cannot begin on this storage
        record = self.read(run.session_id)
        error = None if failure is None else {'code': failure.code, 'message': failure.message,
                                              'requirements': failure.requirements}
        entry = next((r for r in record['runs'] if r['id'] == run.id), {})
        entry.update(state=state, finished_at=time.time(), error=error, tool_calls=loop.trace if loop else [],
                     usage=loop.usage if loop else None)
        record.update(items=items, state=state, last_error=error, version=record['version'] + 1, updated_at=time.time())
        try:
            return self.save(record)
        except AgentFailure as limit:
            if limit.code != 'storage_limit':
                raise
            # The tools already acted, so keep their trace and give up the bulky parts instead.
            for item in record['items']:
                item.pop('native', None)
                if item['role'] == 'tool' and len(item['content']) > 1000:
                    item['content'] = json.dumps({'ok': item['ok'], 'truncated': True, 'text': item['content'][:1000]})
            return self.save(record)

    def run(self, application, args, on_event=None):
        """One user message: the updated conversation, or AgentFailure. Call it without a lock.

        ``timeline`` in the arguments adds the timeline fields to the tool events; without it they keep
        the exact form that older clients know. ``on_event`` receives run_start, delta, tool_call,
        tool_result, ping and then exactly one done or error. A failure before run_start changes nothing
        and sends no event.
        """
        if not _valid('agent.run', args) or not args['message'].strip():
            raise ValueError('Invalid agent operation arguments')
        settings, run = self.settings(), agent_runtime.Run(
            args['id'], on_event, timeline=args.get('timeline') is True)
        state, failure, loop, saved = 'failed', AgentFailure('service_unavailable', 'The agent run could not complete'), None, None
        try:
            with application.locked():
                record = self._begin(args, settings, run)
            items = record['items']
            run.emit('run_start', run_id=run.id, session_id=record['id'], version=record['version'],
                     provider=settings.provider, model=settings.model)
            try:
                loop = agent_runtime.ToolLoop(self.provider_factory(settings), application.execute, run,
                                              max_turns=settings.max_turns)
                loop(items)
                state, failure = 'completed', None
            except Cancelled:
                state, failure = 'cancelled', None
            except AgentFailure as error:
                failure = error
            finally:
                with application.locked():
                    saved = self._finish(run, settings, items, loop, state, failure)
                    self._release(run)
        finally:
            self._release(run)
        view, changes = self.view(saved), loop.changes if loop else []
        changed = {'changes_made': changes, 'change_summary': agent_runtime.summarize_changes(changes)}
        if failure is not None:
            run.emit('error', error={'code': failure.code, 'message': failure.message,
                                     'requirements': failure.requirements}, session=view, **changed)
            raise failure
        run.emit('done', session=view, **changed)
        return view

    def _release(self, run):
        with self.runs_lock:
            if self.runs.get(run.session_id) is run:
                del self.runs[run.session_id]
