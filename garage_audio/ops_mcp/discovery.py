"""``system_capabilities`` of the ops server: every tool, by domain, with what this configuration allows
(stdlib only).

It is built from the live tool list, this server's configuration and the limits in ``capability_registry``
and ``audio_config``, and contacts nothing: it also answers when the stack is down.
"""
import re

from ..capability_registry import BOUNDS, PLAY_CAP_SECONDS
from . import approval, scenes

POLICY = 'agent applies changes directly within hard speaker-safety bounds'
# domain: (title, tools). Every tool of ``tools.TOOLS`` is in exactly one domain (tested).
DOMAINS = {
    'playback': ('Playback, volume and players (Music Assistant)', (
        'ma_list_players', 'ma_get_queue', 'ma_search', 'ma_play_media', 'ma_player_command', 'ma_stop_playback',
        'ma_set_volume', 'ma_set_mute', 'ma_group_players', 'ma_ungroup_player')),
    'dsp': ('EQ, levels, delay and crossover', (
        'dsp_get_config', 'dsp_get_filters', 'dsp_get_levels', 'dsp_set_main_volume', 'dsp_set_mute',
        'dsp_confirm_change', 'dsp_update_peq', 'dsp_set_channel_delay', 'dsp_set_channel_gain', 'dsp_set_crossover',
        'dsp_identify_speaker', 'tuning_status')),
    'snapshots_presets': ('Snapshots, presets, listening scenes, profile bundles, A/B comparison and backups', (
        'dsp_snapshot_list', 'dsp_snapshot_save', 'dsp_snapshot_restore', 'dsp_snapshot_delete', 'dsp_preset_list',
        'dsp_preset_apply', 'dsp_ab_compare', 'dsp_list_backups', 'dsp_restore_backup',
        'scene_list', 'scene_preview', 'scene_save', 'scene_delete', 'scene_apply', 'scene_revert',
        'bundle_export', 'bundle_validate', 'bundle_diff', 'bundle_import', 'bundle_rollback')),
    'automation': ('Source routing rules, fleet sync planning and audit reports', (
        'routing_rules_list', 'routing_rule_save', 'routing_rule_delete', 'routing_simulate', 'fleet_targets_list',
        'fleet_target_upsert', 'fleet_sync_plan', 'audit_report_generate')),
    'acoustics': ('Target curves, cut-only EQ plans, crossover plans, room acoustics, room decay, multiple subwoofers, '
                  'loudness compensation, SPL budget, multi-zone sync and gain staging, measurement quality, '
                  'speaker and seat placement, speaker protection and limiter calibration, amplifier matching '
                  'and cable loss, speaker enclosures and port tuning, room treatment and acoustic panels, '
                  'power circuit budget and ground-loop safety, blind ABX listening tests, '
                  'garage climate drift and equipment endurance, shop noise floor and hearing safety, '
                  'speaker coverage and aiming, stereo imaging and early reflections, phase alignment and group delay, '
                  'hardware bill of materials and signal-chain compatibility, DSP configuration linting and '
                  'comparison, loudness matching for listening tests, maintenance schedule and baseline drift, '
                  'speaker wire and interconnect cable runs, audio profile comparison and safe migration, '
                  'amplifier rack heat and cabinet ventilation, passive crossover networks and tweeter protection '
                  'capacitors, QRD and skyline diffuser design', (
        'target_curves_list', 'target_curve_save', 'target_curve_delete', 'target_peq_synthesize',
        'crossover_plan_generate', 'crossover_plan_audit', 'room_modes_analyze', 'room_sbir_analyze',
        'room_response_classify', 'room_decay_analyze', 'room_decay_compare', 'room_decay_treatment',
        'multisub_optimize', 'multisub_simulate', 'multisub_audit', 'loudness_contour_plan',
        'spl_headroom_budget', 'safe_listening_plan', 'loudness_plan_audit', 'zone_sync_plan',
        'zone_sync_calibrate', 'zone_sync_audit', 'gain_staging_analyze', 'dac_channel_matrix',
        'gain_staging_audit', 'mic_calibration_audit', 'sweep_quality_audit', 'measurement_session_audit',
        'placement_evaluate', 'placement_optimize', 'placement_audit', 'limiter_design',
        'limiter_simulate', 'limiter_audit', 'amp_match_evaluate', 'amp_match_cable_loss',
        'amp_match_audit', 'enclosure_design', 'enclosure_compare', 'enclosure_audit',
        'treatment_porous', 'treatment_plan', 'treatment_audit', 'power_circuit_budget',
        'ground_loop_diagnose', 'power_plan_audit', 'abx_test_plan', 'abx_test_score', 'abx_test_audit',
        'environment_drift_analyze', 'environment_endurance_assess', 'environment_plan_audit',
        'noise_floor_assess', 'noise_exposure_plan', 'noise_plan_audit', 'coverage_evaluate',
        'coverage_map', 'coverage_plan_audit', 'imaging_mirror_points', 'imaging_comb_filter',
        'imaging_plan_audit', 'phase_crossover_align', 'phase_group_delay', 'phase_plan_audit',
        'bom_check_compatibility', 'bom_budget_plan', 'bom_audit', 'dsp_lint_check',
        'dsp_lint_chain_response', 'dsp_lint_diff', 'abx_level_match', 'maintenance_drift', 'maintenance_schedule',
        'maintenance_audit', 'cabling_speaker_run', 'cabling_interconnect_run', 'cabling_audit',
        'profile_diff_compare', 'profile_diff_migration_plan', 'profile_diff_audit',
        'rack_thermal_heat_load', 'rack_thermal_ventilation', 'rack_thermal_audit', 'passive_crossover_tweeter_cap',
        'passive_crossover_network', 'passive_crossover_audit', 'diffuser_qrd_design', 'diffuser_skyline_design',
        'diffuser_audit')),
    'history': ('Acoustic measurement history, before/after comparison and room drift', (
        'acoustic_history_list', 'acoustic_history_get', 'acoustic_history_record', 'acoustic_history_compare',
        'acoustic_history_drift')),
    'measurement': ('Measurement and guided sessions', (
        'measure_plan', 'measure_status', 'measure_list_devices', 'measure_get', 'measure_noise_check',
        'measure_level_check', 'measure_sweep', 'measure_abort', 'measure_average', 'measure_session_start',
        'measure_session_status', 'measure_session_confirm_placement', 'measure_session_advance',
        'measure_session_finish', 'measure_session_cancel', 'room_import_measurement', 'room_list_measurements')),
    'calibration': ('Microphone calibration, room correction and guided tuning', (
        'measure_import_calibration', 'measure_list_calibrations', 'measure_calibration_status', 'measure_mic_detect',
        'measure_calibration_fetch', 'room_compare_to_target', 'room_propose_peq', 'room_propose_alignment',
        'room_preview_yaml', 'room_apply_correction', 'room_confirm_correction', 'room_revert_correction',
        'guided_tuning_start', 'guided_tuning_status', 'guided_tuning_next', 'guided_tuning_ab', 'guided_tuning_commit',
        'guided_tuning_rollback', 'guided_tuning_cancel')),
    'rooms': ('Room profile and room modes', ('room_profile_get', 'room_profile_update', 'room_modes')),
    'diagnostics': ('Finding and fixing faults', (
        'diagnostics_analyze', 'diagnostics_remediate', 'diagnose', 'get_recent_logs')),
    'system': ('System state, health, recovery and discovery', (
        'system_capabilities', 'get_status', 'get_supervisor_state', 'get_heartbeat', 'get_containers',
        'check_music_assistant', 'get_ops_config', 'plan_recovery', 'recover_audio_stack')),
    'agent': ('Delegation to the on-platform agent', ('agent_ask',)),
}
DOMAIN_OF = {name: domain for domain, (_, names) in DOMAINS.items() for name in names}
# Tools whose handlers refuse the other mode (tested against the handlers).
WORKER_ONLY = frozenset({
    'dsp_set_crossover', 'dsp_snapshot_list', 'dsp_snapshot_save', 'dsp_snapshot_restore', 'dsp_snapshot_delete',
    'dsp_preset_list', 'dsp_preset_apply', 'dsp_ab_compare', 'dsp_identify_speaker', 'room_confirm_correction',
    'room_revert_correction', 'agent_ask', *scenes.WORKER_ONLY})
LOCAL_ONLY = frozenset({'dsp_set_main_volume', 'dsp_set_mute', 'dsp_confirm_change', 'dsp_restore_backup'})
# worker_dsp._direct_only
NO_REVIEWED_FORM = frozenset({'dsp_snapshot_restore', 'dsp_identify_speaker', 'scene_apply', 'scene_revert'})
# What a description starts with that this report says in fields of its own.
_MODE_PREFIX = re.compile(r'^(?:Worker mode only\. |Worker mode: |LEGACY websocket path(?: \(refused in worker mode\))?\. )')


def _purpose(text):
    """The first sentence of a tool description. "e.g. x" does not end one."""
    first = re.split(r'(?<=[^.\s][^.\s][.?]) (?=[A-Z]|[a-z]+_[a-z]+ )|(?<=\)\.) ', _MODE_PREFIX.sub('', text), maxsplit=1)[0]
    return first[0].upper() + first[1:]


def _parameters(schema):
    return [{'name': name, 'type': value.get('type'), 'required': name in schema['required']}
            for name, value in schema['properties'].items()]


def _availability(config, name):
    """(available in the current mode, why not)."""
    if name in WORKER_ONLY and not config.worker_mode:
        return False, 'needs worker mode (worker.url in the ops server configuration)'
    if name in LOCAL_ONLY and config.worker_mode:
        return False, 'local mode only: in worker mode the device worker is the only DSP writer'
    return True, None


def _limitation(config, tool, on, gate_message):
    """What the switches of this server take away from a tool that its mode offers, or None."""
    if not on:
        return gate_message(tool)
    if tool.name == 'diagnostics_remediate' and not config.allow_playback:
        return ('without allow_playback only dry_run works' if config.worker_mode else
                'without allow_playback it does not unmute')
    if tool.name in NO_REVIEWED_FORM and config.require_approval:
        return 'refused while require_approval is set'
    return None


def safety(config):
    """The limits in force, each from the constant or the configuration that enforces it."""
    worker = config.worker_mode
    # A configured boost counts only in local mode with require_approval (config.py).
    gain = BOUNDS['eq_gain_db'][1] if worker else config.policy.max_boost_db
    measure = BOUNDS['measurement_dbfs'][1]
    identify = BOUNDS['identify_level_dbfs'][1]
    configured = config.measure_policy.sweep_level_max_dbfs
    return {
        'eq': {'cut_only': gain <= 0, 'max_gain_db': gain},
        'protection_limiter': {
            'can_be_disabled_by_a_tool': False,
            'note': 'The device worker compiles it into every configuration.' if worker else
                    'No tool can remove or weaken a limiter of the active CamillaDSP configuration; whether that '
                    'configuration has one is in dsp_get_config.'},
        'measurement_ceiling_dbfs': {'hard': measure, 'effective': min(measure, configured)},
        'identify_ceiling_dbfs': {'hard': identify, 'effective': min(identify, configured)},
        'tweeter_highpass': {'mandatory': True, 'lowest_floor_hz': BOUNDS['tweeter_highpass_hz'][0],
                             'note': 'For every bi-amp layout. The owner protection policy can only raise the floor.'},
        'play_cap': {'seconds': PLAY_CAP_SECONDS, 'hours': PLAY_CAP_SECONDS / 3600, 'extendable': False,
                     'enforced_by': 'the device worker',
                     'note': 'No tool can extend it.' if worker else
                             'No tool can extend it. In local mode there is no device worker, and this server does not '
                             'enforce the cap itself.'},
    }


def capabilities(ctx, args):
    from . import tools  # tools imports this module
    config, only = ctx.config, args.get('domain')
    canonical = {item['name']: item['canonical'] for item in tools.registry()}
    groups = {domain: {'title': title, 'tools': []} for domain, (title, _) in DOMAINS.items() if only in (None, domain)}
    for tool in tools.TOOLS:
        domain = DOMAIN_OF[tool.name]
        if domain not in groups:
            continue
        on = tools.enabled(config, tool)
        available, reason = _availability(config, tool.name)
        groups[domain]['tools'].append({
            'name': tool.name, 'domain': domain, 'access': tool.access, 'purpose': _purpose(tool.description),
            'parameters': _parameters(tool.schema), 'enabled': on, 'available_in_current_mode': available,
            'reason': reason or _limitation(config, tool, on, tools.gate_message), 'canonical': canonical[tool.name]})
    return {'mode': 'worker' if config.worker_mode else 'local',
            'server_mode': 'worker' if config.worker_mode else 'legacy', 'policy': POLICY,
            'approval_required': config.require_approval,
            **({'approval': f'{approval.SCRIPT}, run by a human'} if config.require_approval else {}),
            'switches': {k: getattr(config, k) for k in ('allow_write', 'allow_playback', 'allow_measure')},
            'safety_invariants': safety(config), 'domain_filter': only, 'available_domains': list(DOMAINS),
            'tool_count': sum(len(group['tools']) for group in groups.values()), 'domains': groups,
            'note': 'enabled is the switch state of this server; available_in_current_mode is whether the handler '
                    'works in this mode. This list contacts nothing: diagnostics_analyze reads the live state.'}
