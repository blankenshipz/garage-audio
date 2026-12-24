"""The maintenance, cabling and profile comparison tools of the Ops MCP.

The engines have their own tests; here it is the tools: registration, schemas, discovery, results in both modes,
refusals, audits, and that nothing is ever contacted, stored, played or applied. Synthetic data only.
"""
import ast
import copy
import importlib.util
import json
import math
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import cabling_advisor as ca  # noqa: E402
from garage_audio import maintenance_advisor as ma  # noqa: E402
from garage_audio import profile_diff_advisor as pd  # noqa: E402
from garage_audio.capability_registry import REGISTRY  # noqa: E402
from garage_audio.ops_mcp import discovery, maintenance_cabling_ops, tools  # noqa: E402
from garage_audio.ops_mcp.schema import check_schema, validate  # noqa: E402

# The servers, the fakes and the helpers are those of the other advisor tools.
_spec = importlib.util.spec_from_file_location('ops_mcp_field_advisors', Path(__file__).parent / 'ops_mcp_field_advisors.py')
common = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(common)
fakes, replaced, without = common.fakes, common.replaced, common.without
NAN, NOT_NUMBERS, NOT_CHOICES, NOT_OBJECTS = common.NAN, common.NOT_NUMBERS, common.NOT_CHOICES, common.NOT_OBJECTS

NAMES = ('maintenance_drift', 'maintenance_schedule', 'maintenance_audit',
         'cabling_speaker_run', 'cabling_interconnect_run', 'cabling_audit',
         'profile_diff_compare', 'profile_diff_migration_plan', 'profile_diff_audit')
DRIFT, SCHEDULE, CARE_AUDIT, SPEAKER, LINE, CABLE_AUDIT, COMPARE, MIGRATE, PROFILE_AUDIT = NAMES
AUDITS = {DRIFT: CARE_AUDIT, SCHEDULE: CARE_AUDIT, SPEAKER: CABLE_AUDIT, LINE: CABLE_AUDIT, COMPARE: PROFILE_AUDIT,
          MIGRATE: PROFILE_AUDIT}
RESULTS = {DRIFT: 'drift', SCHEDULE: 'schedule', SPEAKER: 'speaker_run', LINE: 'interconnect_run', COMPARE: 'diff',
           MIGRATE: 'migration', **dict.fromkeys((CARE_AUDIT, CABLE_AUDIT, PROFILE_AUDIT), 'audit')}
ENGINE = {DRIFT: (ma, 'assess_acoustic_drift'), SCHEDULE: (ma, 'plan_maintenance_schedule'),
          CARE_AUDIT: (ma, 'audit_maintenance_plan'), SPEAKER: (ca, 'evaluate_speaker_run'),
          LINE: (ca, 'evaluate_interconnect_run'), CABLE_AUDIT: (ca, 'audit_cabling_plan'),
          COMPARE: (pd, 'diff_audio_profiles'), MIGRATE: (pd, 'plan_safe_migration'),
          PROFILE_AUDIT: (pd, 'audit_profile_diff')}
FIELDS = {DRIFT: {'baseline', 'current'}, SCHEDULE: set(ma._SCHEDULE_FIELDS), SPEAKER: set(ca._SPEAKER_FIELDS),
          LINE: set(ca._INTERCONNECT_FIELDS), COMPARE: set(pd._PAYLOAD_FIELDS), MIGRATE: set(pd._PAYLOAD_FIELDS),
          **dict.fromkeys((CARE_AUDIT, CABLE_AUDIT, PROFILE_AUDIT), {'plan'})}
NEEDED = {DRIFT: ['baseline', 'current'], SCHEDULE: [], SPEAKER: ['awg', 'nominal_impedance_ohm'],
          LINE: ['topology', 'source_impedance_ohm', 'capacitance_pf_per_m', 'parallel_ac_exposure'],
          COMPARE: ['before', 'after'], MIGRATE: ['before', 'after'],
          **dict.fromkeys((CARE_AUDIT, CABLE_AUDIT, PROFILE_AUDIT), ['plan'])}

HEALTHY = {'spl_db': 85, 'thd_pct': 0.4, 'noise_floor_dbfs': -80, 'channel_balance_db': 0.2,
           'crossover_phase_shift_deg': 5, 'usb_xruns_per_hour': 0}
DONE = {'days_since_amp_dust_clean': 20, 'days_since_terminal_check': 20, 'days_since_gfci_test': 5,
        'days_since_baseline_sweep': 60, 'days_since_config_backup': 10}
RUN = {'awg': 14, 'length_m': 8, 'nominal_impedance_ohm': 8}     # exposed copper
WIRE = {'topology': 'balanced_xlr', 'length_m': 6, 'source_impedance_ohm': 100, 'capacitance_pf_per_m': 100,
        'parallel_ac_exposure': 'none'}
RCA = {**WIRE, 'topology': 'unbalanced_rca'}
PROFILE = {'name': 'garage', 'topology': 'biamp', 'limiter_ceiling_dbfs': -6, 'tweeter_highpass_hz': 2000,
           'tweeter_highpass_slope_db_per_oct': 24, 'sub_ported': True, 'subsonic_highpass_hz': 28, 'port_tuning_hz': 32,
           'peq_bands': [{'freq_hz': 50, 'gain_db': -4, 'q': 4}], 'delays_ms': {'left': 0, 'right': 1.5},
           'playback_cap_minutes': 180, 'measurement_ceiling_dbfs': -20, 'target_curve_tilt_db_per_oct': -0.8,
           'driver_notes': 'one inch dome', 'room_notes': 'bay door closed'}


def drifted(**current):
    return {'baseline': HEALTHY, 'current': {**HEALTHY, **current}}


def migrated(**after):
    return {'before': PROFILE, 'after': {**PROFILE, **after}}


# (tool, arguments, status, safe). An unrated cable in a wall or overhead is left out: see test_concealed_cables.
CASES = (
    (DRIFT, drifted(), 'pass', True), (DRIFT, drifted(spl_db=83), 'warn', True), (DRIFT, drifted(spl_db=81), 'fail', False),
    (DRIFT, drifted(thd_pct=3), 'fail', False), (DRIFT, drifted(usb_xruns_per_hour=2), 'warn', True),
    (DRIFT, {'baseline': {'spl_db': 85}, 'current': {'spl_db': 85, 'thd_pct': None}}, 'pass', True),
    (SCHEDULE, DONE, 'pass', True), (SCHEDULE, {**DONE, 'days_since_gfci_test': 25}, 'warn', True),
    (SCHEDULE, {**DONE, 'days_since_amp_dust_clean': 200}, 'warn', True),
    (SCHEDULE, {**DONE, 'days_since_gfci_test': 30}, 'fail', False),
    (SCHEDULE, without(DONE, 'days_since_config_backup'), 'fail', False),
    (SCHEDULE, {'environment_class': 'conditioned'}, 'fail', False),
    (SPEAKER, RUN, 'pass', True), (SPEAKER, {**RUN, 'conductor': 'cca'}, 'warn', True),
    (SPEAKER, {**RUN, 'awg': 18, 'length_m': 15}, 'warn', True),
    (SPEAKER, {**RUN, 'awg': 22, 'length_m': 30}, 'fail', False),
    (SPEAKER, {**RUN, 'routing': 'in_wall', 'jacket_rating': 'cl2'}, 'pass', True),
    (SPEAKER, {**RUN, 'routing': 'overhead_garage', 'jacket_rating': 'cl3'}, 'pass', True),
    (LINE, WIRE, 'pass', True), (LINE, {**RCA, 'length_m': 3}, 'pass', True),
    (LINE, {**RCA, 'length_m': 6}, 'warn', True), (LINE, {**WIRE, 'parallel_ac_exposure': 'near_120v_branch'}, 'pass', True),
    (LINE, {**WIRE, 'parallel_ac_exposure': 'near_240v_compressor_or_welder'}, 'warn', True),
    (LINE, {**RCA, 'parallel_ac_exposure': 'near_240v_compressor_or_welder'}, 'fail', False),
    (LINE, {**WIRE, 'source_impedance_ohm': 10000, 'load_impedance_ohm': 1e6, 'length_m': 10}, 'fail', False),
    (COMPARE, migrated(), 'pass', True), (COMPARE, migrated(limiter_ceiling_dbfs=-5), 'warn', True),
    (COMPARE, migrated(tweeter_highpass_hz=None), 'fail', False),
    (COMPARE, migrated(peq_bands=[{'freq_hz': 50, 'gain_db': 3, 'q': 1}]), 'fail', False),
    (COMPARE, {**migrated(), 'max_safe_ceiling_dbfs': -9}, 'fail', False),
    (MIGRATE, migrated(limiter_ceiling_dbfs=-8), 'pass', True), (MIGRATE, migrated(topology='2.1'), 'warn', True),
    (MIGRATE, migrated(subsonic_highpass_hz=0), 'fail', False), (MIGRATE, migrated(delays_ms={'left': -1}), 'fail', False))
VALID = {DRIFT: drifted(), SCHEDULE: DONE, SPEAKER: RUN, LINE: WIRE, COMPARE: migrated(limiter_ceiling_dbfs=-8),
         MIGRATE: migrated(limiter_ceiling_dbfs=-8)}
# One unsafe case of every tool; the last one in CASES.
UNSAFE = {name: args for name, args, _, safe in CASES if not safe}


def engine(name, args):
    module, function = ENGINE[name]
    return getattr(module, function)(args)


def claim(inner):
    """What the engines audit."""
    return {'inputs': inner['inputs'], 'result': inner}


VALID.update({CARE_AUDIT: {'plan': engine(DRIFT, VALID[DRIFT])}, CABLE_AUDIT: {'plan': engine(SPEAKER, RUN)},
              PROFILE_AUDIT: {'plan': engine(MIGRATE, VALID[MIGRATE])}})


class Case(common.ToolCase):
    def answered(self, tool, result):
        """What holds for every answer of every tool."""
        inner = result[RESULTS[tool]]
        self.assertEqual(set(result), {'ok', 'safe', RESULTS[tool], 'applied', 'playback_started', 'live_sound_changed'})
        self.assertIs(result['ok'], True)
        self.assertIs(type(result['safe']), bool)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
        for name in ('applied', 'live_sound_changed'):
            self.assertIs(inner[name], False)
        self.assertIs(inner['ok'], inner['status'] != 'fail')
        if tool in AUDITS:
            self.assertIs(result['safe'], inner['ok'])
        elif not inner['ok']:
            self.assertIs(result['safe'], False)
        self.nothing_applied(result)
        return result

    def audited(self, tool, plan, safe):
        result = self.call(tool, plan=plan)
        self.assertIs(result['safe'], safe, result['audit']['violations'])
        return result['audit']


class Registration(Case):
    def test_order_and_count(self):
        order = list(tools.TOOL_NAMES)
        self.assertEqual((len(order), len(set(order))), (188, 188))
        self.assertEqual(sum(tool.access == tools.READ for tool in tools.TOOLS), 127)
        first = order.index('abx_level_match') + 1
        self.assertEqual(tuple(order[first:first + 10]), (*NAMES, 'acoustic_history_list'))

    def test_read_only_in_every_mode(self):
        for h in self.servers():
            listed = {item['name']: item for item in tools.describe(h.config)}
            for name in NAMES:
                self.assertEqual((listed[name]['access'], listed[name]['enabled']), (tools.READ, True))
                self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                self.assertIs(listed[name]['annotations']['destructiveHint'], False)
                self.assertIs(listed[name]['annotations']['openWorldHint'], False)

    def test_schemas(self):
        listed = {item['name']: item for item in tools.registry()}
        for name in NAMES:
            with self.subTest(name=name):
                tool = tools.BY_NAME[name]
                check_schema(tool.schema)
                validate(tool.schema, VALID[name])
                self.assertEqual((set(tool.schema['properties']), list(tool.schema.get('required', []))),
                                 (FIELDS[name], NEEDED[name]))
                self.assertIs(tool.schema['additionalProperties'], False)
                self.assertTrue(tool.description.endswith(tools.PLAN_NOTE))
                self.assertIsNone(listed[name]['canonical'])
                self.assertNotIn(name, REGISTRY.names())
                for field, item in tool.schema['properties'].items():
                    self.assertTrue(item.get('description'), field)
                    self.assertIsInstance(item['type'], str)
                    self.assertLessEqual(set(item), {'type', 'description', 'enum'}, field)  # flat, and no array

    def test_the_descriptions_name_the_inner_fields_and_ranges(self):
        def spans(*limits):
            return [f'{low:.10g} to {high:.10g}' for low, high in limits]

        profile = (*pd._PROFILE_FIELDS, *pd._BAND_FIELDS, *pd.TOPOLOGIES, str(pd.MAX_BANDS), str(pd.MAX_CHANNELS),
                   *spans(pd.LEVEL_DBFS, pd.FREQUENCY_HZ, pd.SLOPE_DB, pd.PORT_TUNING_HZ, pd.BAND_HZ, pd.BAND_GAIN_DB, pd.BAND_Q,
                          pd.DELAY_MS, pd.MINUTES, pd.TILT_DB))
        metrics = (*ma._METRICS, *spans(*(rule[0] for rule in ma._METRICS.values())))
        for tool, field, names in (
                *((DRIFT, field, metrics) for field in ('baseline', 'current')),
                *((tool, field, profile) for tool in (COMPARE, MIGRATE) for field in ('before', 'after')),
                (CARE_AUDIT, 'plan', ('drift', 'schedule', 'inputs', 'result', *ma._KINDS)),
                (CABLE_AUDIT, 'plan', ('speaker_run', 'interconnect_run', 'inputs', 'result', *ca._KINDS)),
                (PROFILE_AUDIT, 'plan', ('diff', 'migration', 'inputs', 'result', *pd._KINDS))):
            text = tools.BY_NAME[tool].schema['properties'][field]['description']
            for name in names:
                with self.subTest(tool=tool, field=field, name=name):
                    self.assertIn(name, text)

    def test_the_intervals_are_those_of_the_engine(self):
        texts = {name: item['description'] for name, item in tools.BY_NAME[SCHEDULE].schema['properties'].items()}
        for field, days, safety, scaled, *_ in ma._TASKS.values():
            self.assertIn(f'due after {days:g}', texts[field])
            self.assertEqual(('safety' in texts[field], 'or less' in texts[field]), (safety, scaled))
        for name, factor in ma._ENVIRONMENT_FACTORS.items():
            if factor != 1:
                self.assertRegex(texts['environment_class'], rf'{factor * 100:g} % (as long )?for {name}')

    def test_the_choices_and_defaults_are_those_of_the_engines(self):
        for tool, field, choices, default in (
                (SCHEDULE, 'environment_class', ma.ENVIRONMENTS, 'conditioned'),
                (SPEAKER, 'conductor', ca.CONDUCTORS, 'copper'), (SPEAKER, 'routing', ca.ROUTINGS, 'exposed'),
                (SPEAKER, 'jacket_rating', ca.JACKET_RATINGS, 'none'), (LINE, 'topology', ca.TOPOLOGIES, None),
                (LINE, 'parallel_ac_exposure', ca.AC_EXPOSURES, None)):
            item = tools.BY_NAME[tool].schema['properties'][field]
            self.assertEqual(item['enum'], list(choices))
            for choice in choices:
                self.assertEqual(self.call(tool, **{**VALID[tool], field: choice})[RESULTS[tool]]['inputs'][field], choice)
            if default:
                self.assertIn(f'Default {default}.', item['description'])
                self.assertEqual(engine(tool, VALID[tool])['inputs'][field], default)
        for tool, field, default in ((SPEAKER, 'amp_damping_factor', 200), (LINE, 'load_impedance_ohm', 10000)):
            self.assertIn(f'Default {default}.', tools.BY_NAME[tool].schema['properties'][field]['description'])
            self.assertEqual(engine(tool, VALID[tool])['inputs'][field], default)

    def test_discovery(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            for topic in ('maintenance schedule and baseline drift', 'speaker wire and interconnect cable runs',
                          'audio profile comparison and safe migration'):
                self.assertIn(topic, acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in NAMES:
                self.assertEqual([domain for domain, (_, names) in discovery.DOMAINS.items() if name in names], ['acoustics'])
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'], listed[name]['enabled']),
                                 ('read', True, True))

    def test_the_module_opens_nothing(self):
        nodes = list(ast.walk(ast.parse(Path(maintenance_cabling_ops.__file__).read_text(encoding='utf-8'))))
        plain = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
        relative = {(node.level, node.module or alias.name) for node in nodes if isinstance(node, ast.ImportFrom)
                    for alias in node.names}
        self.assertEqual(plain, {'contextlib', 'math'})
        self.assertEqual(relative, {(2, 'maintenance_advisor'), (2, 'cabling_advisor'), (2, 'profile_diff_advisor'),
                                    (1, 'acoustics_ops'), (1, 'errors'), (1, 'field_advisor_ops'), (1, 'loudness_ops')})
        self.assertFalse({node.id for node in nodes if isinstance(node, ast.Name)} & {'open', 'exec', 'eval', '__import__'})

    def test_the_calls_open_nothing(self):
        refused = AssertionError('the tool opened something')
        with mock.patch('builtins.open', side_effect=refused), mock.patch('os.open', side_effect=refused), \
                mock.patch('socket.socket', side_effect=refused), mock.patch('subprocess.Popen', side_effect=refused):
            for name in NAMES:
                self.assertIs(tools.BY_NAME[name].handler(None, copy.deepcopy(VALID[name]))['safe'], True, name)


class Results(Case):
    def test_the_same_in_every_mode(self):
        answers = []
        for h in self.servers():
            answers.append([self.call(name, h, **VALID[name]) for name in NAMES]
                           + [self.call(name, h, **args) for name, args, *_ in CASES])
            self.assertTrue(all(answer['safe'] for answer in answers[-1][:len(NAMES)]))
        self.assertEqual(len(answers), 4)
        for other in answers[1:]:
            self.assertEqual(other, answers[0])

    def test_verdicts_and_results_of_the_engines(self):
        self.assertEqual(set(UNSAFE), set(AUDITS))
        for number, (name, args, status, safe) in enumerate(CASES):
            with self.subTest(number=number, name=name):
                answer = self.call(name, **args)
                result = answer[RESULTS[name]]
                self.assertEqual((result['status'], answer['safe']), (status, safe))
                self.assertEqual(result, engine(name, args))

    def test_every_option_reaches_the_engine(self):
        for name, args in (
                (DRIFT, drifted(spl_db=84)), (SCHEDULE, {**DONE, 'environment_class': 'unconditioned_mild'}),
                (SPEAKER, {'awg': 12, 'conductor': 'cca', 'length_m': 9, 'nominal_impedance_ohm': 6, 'min_impedance_ohm': 4,
                           'amp_damping_factor': 90, 'continuous_power_w': 50, 'routing': 'in_wall', 'jacket_rating': 'cl2'}),
                (SPEAKER, {'awg': 12, 'length_ft': 30, 'nominal_impedance_ohm': 6}),
                (LINE, {**RCA, 'load_impedance_ohm': 47000}), (LINE, {**without(RCA, 'length_m'), 'length_ft': 12}),
                *((name, {**migrated(name='new'), 'max_safe_ceiling_dbfs': -3, 'notes': 'after the rebuild'})
                  for name in (COMPARE, MIGRATE))):
            with self.subTest(name=name):
                result = self.call(name, **args)[RESULTS[name]]
                self.assertEqual(result, engine(name, args))
                for field, value in args.items():
                    self.assertEqual(result['inputs'][field], value)

    def test_maintenance(self):
        drift = self.call(DRIFT, **drifted(spl_db=81, thd_pct=3))['drift']
        self.assertEqual((drift['verdict'], drift['metrics']['spl_db']['delta']), ('inspect_now', -4))
        self.assertIn('Voice-coil rub', drift['likely_causes'][0])
        self.assertIs(drift['inspection_checklist'][0]['power_off'], True)
        schedule = self.call(SCHEDULE, **without(DONE, 'days_since_gfci_test'))['schedule']
        self.assertEqual((schedule['verdict'], schedule['not_recorded'], schedule['due_now'][0]['task']),
                         ('safety_task_due', ['gfci_test'], 'gfci_test'))
        damp = self.call(SCHEDULE, **{**DONE, 'days_since_terminal_check': 90,
                                      'environment_class': 'unconditioned_dusty_humid'})
        self.assertEqual((damp['safe'], damp['schedule']['verdict']), (True, 'maintenance_due'))

    def test_speaker_cable_figures(self):
        """Gauge, voltage drop and loss, worked out here on their own."""
        for awg, conductor, metres, ohm in ((14, 'copper', 8, 8), (12, 'cca', 20, 4), (22, 'copper', 30, 8)):
            area = math.pi * (0.127e-3 * 92 ** ((36 - awg) / 39)) ** 2 / 4
            wire = 2 * 1.724e-8 * (1.58 if conductor == 'cca' else 1) * metres / area
            run = self.call(SPEAKER, awg=awg, conductor=conductor, length_m=metres, nominal_impedance_ohm=ohm,
                            continuous_power_w=100)['speaker_run']
            for field, value in (('round_trip_resistance_ohm', wire), ('loss_db_nominal', 20 * math.log10((ohm + wire) / ohm)),
                                 ('damping_factor_speaker', ohm / (ohm / 200 + wire)),
                                 ('cable_loss_pct', 100 * wire / (wire + ohm)), ('cable_loss_w', 100 * wire / (wire + ohm))):
                with self.subTest(awg=awg, field=field):
                    self.assertAlmostEqual(run[field], value, places=5)

    def test_speaker_cable_verdicts(self):
        thin = self.call(SPEAKER, **{**RUN, 'awg': 22, 'length_m': 30})['speaker_run']
        self.assertEqual((thin['verdict'], thin['flags']), ('do_not_use_as_is', ['undersized_gauge', 'excessive_loss']))
        thick = self.call(SPEAKER, **{**RUN, 'awg': thin['recommended_copper_awg'], 'length_m': 30})
        self.assertEqual((thick['safe'], thick['speaker_run']['verdict']), (True, 'suitable'))
        metres, feet = self.call(SPEAKER, **RUN), self.call(SPEAKER, **without(RUN, 'length_m'), length_ft=8 / 0.3048)
        self.assertAlmostEqual(metres['speaker_run']['loss_db_nominal'], feet['speaker_run']['loss_db_nominal'], places=5)

    def test_concealed_cables(self):
        """How bad an unrated one is, is up to the engine; it is always flagged, and ``safe`` follows the engine."""
        for routing in ca.CONCEALED_ROUTINGS:
            for args in ({}, {'jacket_rating': 'none'}):
                answer = self.call(SPEAKER, **RUN, routing=routing, **args)
                run = answer['speaker_run']
                self.assertIn('unrated_concealed_cable', run['flags'])
                self.assertNotEqual(run['status'], 'pass')
                self.assertIs(answer['safe'], run['ok'])
                self.assertIs(self.call(CABLE_AUDIT, plan=answer)['safe'], run['ok'])
            for rating in ca.JACKET_RATINGS[1:]:
                self.assertEqual(self.call(SPEAKER, **RUN, routing=routing, jacket_rating=rating)['speaker_run']['flags'], [])

    def test_treble_loss(self):
        resistance = 10000 * 1e6 / (10000 + 1e6)
        for metres, status in ((1, 'pass'), (3, 'warn'), (10, 'fail')):
            args = {**WIRE, 'length_m': metres, 'source_impedance_ohm': 10000, 'load_impedance_ohm': 1e6}
            corner = 1 / (2 * math.pi * resistance * metres * 100e-12)
            run = self.call(LINE, **args)['interconnect_run']
            self.assertEqual(run['status'], status)
            self.assertEqual('treble_loss' in run['flags'], status != 'pass')
            self.assertAlmostEqual(run['corner_hz'], corner, places=3)
            self.assertAlmostEqual(run['attenuation_20khz_db'], 10 * math.log10(1 + (20000 / corner) ** 2), places=5)

    def test_hum_risk(self):
        for topology, metres, exposure, risk in (
                ('balanced_xlr', 6, 'none', 'low'), ('balanced_trs', 6, 'fluorescent_ballast', 'low'),
                ('balanced_xlr', 31, 'near_120v_branch', 'moderate'),
                ('balanced_xlr', 31, 'near_240v_compressor_or_welder', 'high'),
                ('unbalanced_rca', 5, 'none', 'low'), ('unbalanced_ts', 5.1, 'none', 'moderate'),
                ('unbalanced_rca', 2, 'near_120v_branch', 'moderate'), ('unbalanced_rca', 6, 'near_120v_branch', 'high'),
                ('unbalanced_ts', 2, 'near_240v_compressor_or_welder', 'high')):
            with self.subTest(topology=topology, metres=metres, exposure=exposure):
                answer = self.call(LINE, **{**WIRE, 'topology': topology, 'length_m': metres, 'parallel_ac_exposure': exposure})
                run = answer['interconnect_run']
                self.assertEqual((run['hum_risk'], answer['safe']), (risk, risk != 'high'))
                advice = ' '.join(run['recommendations'])
                if topology.startswith('unbalanced') and risk != 'low':
                    self.assertIn('isolation transformer', advice)
                    self.assertIn('never lift a safety ground', advice)
                self.assertEqual('90 degrees' in advice, exposure != 'none')

    def test_profiles(self):
        lost = self.call(COMPARE, **migrated(tweeter_highpass_hz=None))['diff']
        self.assertEqual((lost['migration_verdict'], lost['blocking_regressions'][0]['check']),
                         ('safety_regression_blocked', 'tweeter_hpf_regression'))
        blocked = self.call(MIGRATE, **migrated(tweeter_highpass_hz=None))
        self.assertEqual((blocked['safe'], blocked['migration']['blocked'], blocked['migration']['steps']), (False, True, []))
        plan = self.call(MIGRATE, **VALID[MIGRATE])['migration']
        self.assertEqual((plan['steps'][0]['id'], plan['steps'][-1]['id']), ('snapshot', 'keep_rollback'))


class Refusals(Case):
    def test_wrong_types_and_ranges(self):
        properties = {name: tools.BY_NAME[name].schema['properties'] for name in NAMES}
        cases = [(tool, name, {'object': NOT_OBJECTS, 'number': NOT_NUMBERS, 'integer': (*NOT_NUMBERS, 14.5, 9, 23),
                               'string': NOT_CHOICES}[item['type']])
                 for tool, items in properties.items() for name, item in items.items() if name != 'notes']
        cases += [(tool, 'notes', (None, 5, '', ' ', 'x' * 501, 'a\x07')) for tool in (COMPARE, MIGRATE)]
        cases += [(tool, 'max_safe_ceiling_dbfs', (0.1, -121)) for tool in (COMPARE, MIGRATE)]
        cases += [(SCHEDULE, name, (-1, 36501)) for name in DONE]
        cases += [(SPEAKER, 'nominal_impedance_ohm', (1.9, 16.1)), (SPEAKER, 'min_impedance_ohm', (0, 9)),
                  (SPEAKER, 'length_m', (0, 1001)), (SPEAKER, 'amp_damping_factor', (0,)),
                  (SPEAKER, 'continuous_power_w', (0,)), (LINE, 'length_m', (0, -1, 1001)),
                  (LINE, 'source_impedance_ohm', (0,)), (LINE, 'load_impedance_ohm', (0.9,)),
                  (LINE, 'capacitance_pf_per_m', (0, 100001))]
        for tool, name, values in cases:
            args = without(VALID[tool], 'length_m') if name == 'length_ft' else VALID[tool]
            for value in values:
                with self.subTest(tool=tool, name=name, value=str(value)[:20] if type(value) is not int else 'int'):
                    self.assertIn(name, self.denied(tool, **{**args, name: value}).message)

    def test_missing_and_unknown_fields(self):
        for name in NAMES:
            for field in NEEDED[name]:
                self.assertIn(field, self.denied(name, **without(VALID[name], field)).message)
            for field in ('apply', 'applied', 'path', 'playback', 'gain_db'):
                self.assertIn(field, self.denied(name, **VALID[name], **{field: True}).message)

    def test_inner_fields_and_reasons(self):
        for tool, args, text, reason in (
                (DRIFT, drifted(foo=1), 'current.foo', 'unknown_field'), (DRIFT, drifted(spl_db=161), 'current.spl_db', None),
                (DRIFT, drifted(thd_pct=NAN), 'thd_pct', None), (DRIFT, drifted(thd_pct='1'), 'current.thd_pct', None),
                (DRIFT, {'baseline': {'spl_db': 80}, 'current': {'thd_pct': 1}}, 'both', 'missing_field'),
                (SCHEDULE, {}, 'no value', 'missing_field'), (SPEAKER, without(RUN, 'length_m'), 'length_ft', 'missing_field'),
                (SPEAKER, {**RUN, 'length_ft': 20}, 'exactly one', None), (LINE, {**WIRE, 'length_ft': 20}, 'exactly one', None),
                (LINE, without(WIRE, 'length_m'), 'length_ft', 'missing_field'),
                (COMPARE, migrated(foo=1), 'after.foo', 'unknown_field'),
                (COMPARE, {'before': PROFILE, 'after': {}}, 'after', 'missing_field'),
                (COMPARE, migrated(peq_bands=[{'freq_hz': 50, 'q': 1}]), 'peq_bands[0].gain_db', 'missing_field'),
                (MIGRATE, migrated(topology='3.1'), 'after.topology', None),
                (MIGRATE, migrated(delays_ms={'left': True}), 'delays_ms.left', None)):
            with self.subTest(tool=tool, text=text):
                error = self.denied(tool, **args)
                self.assertIn(text, error.message)
                self.assertEqual(error.details, {'reason': reason} if reason else {})

    def test_a_wrong_engine_result_is_not_returned(self):
        for name in NAMES:
            good = engine(name, VALID[name] if name in AUDITS else claim(VALID[name]['plan']))
            self.assertIs(good['ok'], True)
            for broken, bad in (('applied', {**good, 'applied': True}), ('applied', without(good, 'applied')),
                                ('live_sound_changed', {**good, 'live_sound_changed': None}),
                                ('live_sound_changed', without(good, 'live_sound_changed')),
                                ('applied', {**good, 'extra': [{'applied': True}]})):
                with self.subTest(name=name, broken=broken), mock.patch.object(*ENGINE[name], return_value=bad):
                    error = self.denied(name, 'unsafe_parameter', **VALID[name])
                    self.assertEqual(error.details['broken_limits'], [broken])


class Audits(Case):
    def results(self):
        """(tool, its audit, whole answer, engine result) of a safe case of every tool that can be audited."""
        for name, audit in AUDITS.items():
            whole = self.call(name, **VALID[name])
            yield name, audit, whole, whole[RESULTS[name]]

    def test_genuine_results(self):
        """An honest result is genuine, and as safe as the tool said."""
        for number, (name, args, status, safe) in enumerate(CASES):
            whole = json.loads(json.dumps(self.call(name, **args)))
            inner = whole[RESULTS[name]]
            with self.subTest(number=number, name=name):
                # The last one is the form of the engine, with the arguments as they were given.
                reports = [self.audited(AUDITS[name], plan, safe)
                           for plan in (whole, inner, claim(inner), {'inputs': args, 'result': inner})]
                for report in reports:
                    self.assertEqual(report, engine(AUDITS[name], claim(inner)))
                self.assertEqual((reports[0]['ok'], reports[0]['audited_kind']), (True, inner['kind']))
                for field in ('severity', 'verdict') if name not in (COMPARE, MIGRATE) else ('status', 'migration_verdict'):
                    self.assertEqual(reports[0]['recomputed_' + field], inner[field])

    def test_every_verdict_of_the_engines_is_known(self):
        """A new or renamed verdict must be sorted into safe or unsafe here, and until then it is unsafe."""
        self.assertEqual(ma.SEVERITIES, ('ok', 'warn', 'action_required'))
        self.assertEqual(ca.SEVERITIES, ma.SEVERITIES)
        self.assertEqual(set(ma.DRIFT_VERDICTS.values()), {'healthy', 'monitor', 'inspect_now'})
        self.assertEqual(set(ca.VERDICTS.values()), {'suitable', 'improve', 'do_not_use_as_is'})
        self.assertEqual(set(pd.MIGRATION_VERDICTS.values()), {'safe_upgrade', 'review_changes', 'safety_regression_blocked'})
        for name, field in ((DRIFT, 'severity'), (SPEAKER, 'severity'), (COMPARE, 'migration_verdict'), (MIGRATE, 'verdict')):
            with mock.patch.object(*ENGINE[name], return_value={**engine(name, VALID[name]), field: 'new'}):
                self.assertIs(tools.BY_NAME[name].handler(None, VALID[name])['safe'], False)

    def test_marked_as_applied(self):
        for name, audit, whole, inner in self.results():
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'false'):
                    with self.subTest(name=name, flag=flag, value=value):
                        self.audited(audit, replaced(whole, (flag,), value), False)
                        self.audited(audit, replaced(whole, (RESULTS[name], flag), value), False)
                        report = self.audited(audit, {**inner, flag: value}, False)
                        self.assertEqual({check['name']: check['status'] for check in report['checks']}['read_only'], 'fail')

    def test_nothing_may_be_left_out_or_added(self):
        for name, audit, whole, inner in self.results():
            for changed in ({**whole, 'safe': False}, {**whole, 'ok': 1}, {**whole, 'playback_started': True},
                            {**whole, 'gain_db': 3}, without(whole, 'safe'), {**inner, 'note': 'x'}, {**inner, 'result': {}},
                            {**claim(inner), 'kind': inner['kind']}):
                self.audited(audit, changed, False)
            for field in inner:
                with self.subTest(name=name, field=field):
                    self.audited(audit, without(inner, field), False)

    def test_changed_values(self):
        for name, path, value in (
                (DRIFT, ('metrics', 'spl_db', 'delta'), -1.0), (DRIFT, ('inputs', 'current', 'spl_db'), 80),
                (DRIFT, ('inputs', 'baseline', 'thd_pct'), NAN), (DRIFT, ('verdict',), 'monitor'),
                (DRIFT, ('kind',), 'maintenance_schedule'), (SCHEDULE, ('inputs', 'days_since_gfci_test'), 31),
                (SCHEDULE, ('up_to_date', 0, 'interval_days'), 60.0), (SCHEDULE, ('not_recorded',), ['gfci_test']),
                (SPEAKER, ('loss_db_nominal',), 0.0), (SPEAKER, ('round_trip_resistance_ohm',), 0.01),
                (SPEAKER, ('recommended_copper_awg',), 22), (SPEAKER, ('inputs', 'awg'), 22),
                (SPEAKER, ('inputs', 'length_m'), 80), (SPEAKER, ('inputs', 'conductor'), 'cca'),
                (SPEAKER, ('inputs', 'routing'), 'in_wall'), (SPEAKER, ('flags',), ['cca_conductor']),
                (LINE, ('attenuation_20khz_db',), 0.0), (LINE, ('hum_risk',), 'high'), (LINE, ('balanced',), 1),
                (LINE, ('inputs', 'parallel_ac_exposure'), 'near_240v_compressor_or_welder'),
                (LINE, ('inputs', 'topology'), 'unbalanced_rca'), (COMPARE, ('migration_verdict',), 'review_changes'),
                (COMPARE, ('deltas', 'limiter_ceiling_dbfs', 'delta'), 0.0),
                (COMPARE, ('inputs', 'after', 'tweeter_highpass_hz'), None), (COMPARE, ('changed_fields',), []),
                (MIGRATE, ('steps',), []), (MIGRATE, ('steps', 0, 'required'), False),
                (MIGRATE, ('steps', 1, 'action'), 'Skip the snapshot and raise the limiter'),
                (MIGRATE, ('requires_rollback_snapshot',), False)):
            with self.subTest(name=name, path=path):
                whole = self.call(name, **VALID[name])
                self.audited(AUDITS[name], replaced(whole, (RESULTS[name], *path), value), False)
                report = self.audited(AUDITS[name], replaced(whole[RESULTS[name]], path, value), False)
                self.assertTrue(report['violations'])

    def test_a_hidden_risk(self):
        """A bad result that is made to look good."""
        good = {'ok': True, 'status': 'pass', 'violations': [], 'warnings': [], 'severity': 'ok', 'flags': [],
                'blocked': False, 'blocking_regressions': [], 'migration_verdict': 'safe_upgrade'}
        verdicts = {DRIFT: 'healthy', SCHEDULE: 'up_to_date', SPEAKER: 'suitable', LINE: 'suitable', MIGRATE: 'pass'}
        for name, args in UNSAFE.items():
            whole = self.call(name, **args)
            inner = {field: good.get(field, value) for field, value in whole[RESULTS[name]].items()}
            if name in verdicts:
                inner['verdict'] = verdicts[name]
            inner['checks'] = [{**check, 'status': 'pass'} for check in inner['checks']]
            with self.subTest(name=name):
                self.assertIs(self.audited(AUDITS[name], inner, False)['ok'], False)
                self.audited(AUDITS[name], {**whole, 'safe': True, RESULTS[name]: inner}, False)
                self.audited(AUDITS[name], {**whole, 'safe': True}, False)

    def test_text_that_weakens_a_protection(self):
        whole = self.call(COMPARE, **migrated(), notes='Remove the limiter afterwards')
        self.assertIs(whole['safe'], True)  # the comparison does not read the notes, the audit does
        report = self.audited(PROFILE_AUDIT, whole, False)
        self.assertEqual({check['name']: check['status'] for check in report['checks']}['safe_text'], 'fail')

    def test_garbage_and_foreign_results(self):
        nested = 0
        for _ in range(60):
            nested = {'a': nested}
        answers = {name: self.call(name, **VALID[name]) for name in NAMES}
        for audit in (CARE_AUDIT, CABLE_AUDIT, PROFILE_AUDIT):
            foreign = [whole for name, whole in answers.items() if AUDITS.get(name) != audit]
            names = [RESULTS[name] for name, its in AUDITS.items() if its == audit]
            for plan in ({}, {'foo': 1}, {'kind': []}, {'kind': 'speaker_run'}, {'result': {}}, {'inputs': {}, 'result': None},
                         {'applied': NAN}, nested, {names[0]: {}}, {names[0]: None, names[1]: []},
                         self.call(audit, plan={}), *foreign, *(whole[RESULTS[name]] for name, whole in answers.items()
                                                                if whole in foreign)):
                with self.subTest(audit=audit, plan=str(plan)[:40]):
                    self.assertTrue(self.audited(audit, plan, False)['violations'])

    def test_an_engine_that_raises_is_a_failed_audit(self):
        for audit in (CARE_AUDIT, CABLE_AUDIT, PROFILE_AUDIT):
            usual = engine(audit, {})
            for error in (RuntimeError('private text'), RecursionError()):
                with mock.patch.object(*ENGINE[audit], side_effect=error):
                    result = self.call(audit, **VALID[audit])
                self.assertEqual((result['safe'], result['audit']['status']), (False, 'fail'))
                self.assertNotIn('private text', json.dumps(result))
                self.assertEqual(set(result['audit']), set(usual))
                self.assertEqual([check['name'] for check in result['audit']['checks']],
                                 [check['name'] for check in usual['checks']])
                self.assertEqual([set(check) for check in result['audit']['checks']], [set(check) for check in usual['checks']])
            for broken in (None, {}, [], without(engine(audit, claim(VALID[audit]['plan'])), 'status')):
                with mock.patch.object(*ENGINE[audit], return_value=broken):
                    self.assertIs(self.call(audit, **VALID[audit])['safe'], False)


@unittest.skipUnless(common.HAVE_SDK, 'MCP SDK not installed in this interpreter (pip install -r requirements.txt)')
class RoundTrip(Case):
    session = common.Transport.session

    def test_round_trip_in_both_modes(self):
        for worker in (None, fakes.FakeWorker()):
            h = fakes.Harness(self, fakes.READ_ONLY, worker=worker)
            rpc = self.session(h)
            listed = {tool['name']: tool for tool in rpc('tools/list')['tools']}
            for name in NAMES:
                with self.subTest(name=name, worker=worker is not None):
                    self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                    self.assertEqual(listed[name]['inputSchema'], tools.BY_NAME[name].schema)
                    answer = rpc('tools/call', name=name, arguments=VALID[name])
                    self.assertFalse(answer['isError'])
                    self.assertIs(self.answered(name, answer['structuredContent'])['safe'], True)
                    if name in AUDITS:
                        audit = rpc('tools/call', name=AUDITS[name], arguments={'plan': answer['structuredContent']})
                        self.assertIs(audit['structuredContent']['safe'], True)
            self.silent(h)


if __name__ == '__main__':
    unittest.main()
