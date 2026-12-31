#!/usr/bin/env python3
"""Tests of plan_turntable_chain.py. Standard library only.

  python3 -m unittest examples/phono-analog/test_turntable_chain.py -v

What the script prints is compared with what the two advisors return for the same inputs. All values are made up.
"""
import ast
import contextlib
import functools
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'phono-analog' / 'plan_turntable_chain.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import analog_input_advisor as analog  # noqa: E402
from garage_audio import phono_cartridge_advisor as phono  # noqa: E402

EXPECTED = {'mm-scarlett-2i2': 'PASS', 'mm-umc1820': 'PASS', 'mm-long-cable-treble': 'WARN', 'mc-low-mc-preamp': 'PASS',
            'mc-low-into-mm-input': 'FAIL', 'ported-sub-with-filter': 'PASS', 'ported-sub-no-filter': 'FAIL',
            'heavy-arm-soft-cartridge': 'WARN', 'long-rca-hum-and-clip': 'FAIL', 'cassette-deck-line': 'PASS',
            'balanced-plus4-mixer': 'PASS'}
SCARLETT, UMC, LONG, MC, WRONG, FILTERED, PORTED, HEAVY, HUM, TAPE, MIXER = EXPECTED
ERROR = r'\Aerror: [^\n]+\n\Z'

spec = importlib.util.spec_from_file_location('plan_turntable_chain', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)

NUMBERS = [name for name, (_, allowed, _) in planner.OPTIONS.items()
           if allowed is not bool and type(allowed[0]) is float]
CHOICES = [name for name, (_, allowed, _) in planner.OPTIONS.items()
           if allowed is not bool and type(allowed[0]) is not float]
FLAGS = [name for name, (_, allowed, _) in planner.OPTIONS.items() if allowed is bool]


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, capture_output=True, text=True, timeout=60)


@functools.cache
def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = planner.main(list(args))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


def refuse_constant(name):
    raise AssertionError(f'{name} in the JSON')


def data(*args):
    code, out, err = call('--json', *args)
    if err:
        raise AssertionError(err)
    result = json.loads(out, parse_constant=refuse_constant)
    if code != (result['status'] == 'FAIL') or code != result['exit_code']:
        raise AssertionError(f'exit {code} with status {result["status"]}')
    return result


def text(*args):
    code, out, err = call(*args)
    if err or code not in (0, 1):
        raise AssertionError((code, err))
    return out


def words(value):
    return ' '.join(value.split())


def codes(result, section=None):
    return {item['code']: item['severity'] for item in result['findings'] if section in (None, item['section'])}


def chain_of(result):
    return result['reports']['phono_chain']


def part(result, name):
    return result['reports']['analog_audit']['sections'][name]


class Case(unittest.TestCase):
    maxDiff = None

    def assert_refused(self, *args, message=''):
        for more in ((), ('--json',)):
            code, out, err = call(*args, *more)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ERROR)
            self.assertIn(message, err)

    def assert_input(self, name, value, *args):
        """The option arrives in the inputs and is listed as an override."""
        result = data(*args)
        self.assertEqual(result['inputs'][name], value)
        self.assertEqual(result['overrides'][name]['value'], value)
        return result


class Presets(Case):
    def assert_preset(self, name):
        result = data('--preset', name)
        self.assertEqual((result['preset'], result['status']), (name, EXPECTED[name]))
        done = run('--preset', name)
        self.assertEqual((done.returncode, done.stderr), (int(EXPECTED[name] == 'FAIL'), ''))
        self.assertIn(f'OVERALL STATUS: {EXPECTED[name]}\n', done.stdout)
        return result

    def test_names(self):
        self.assertEqual(tuple(planner.PRESETS), tuple(EXPECTED))

    def test_every_status_is_covered(self):
        self.assertEqual({data('--preset', name)['status'] for name in EXPECTED}, {'PASS', 'WARN', 'FAIL'})

    def test_mm_scarlett(self):
        result = self.assert_preset(SCARLETT)
        self.assertEqual(set(codes(result).values()), {'PASS'})
        self.assertEqual(part(result, 'adc')['inputs']['adc_max_input_dbu'], 22)

    def test_mm_umc1820(self):
        result = self.assert_preset(UMC)
        self.assertEqual(set(codes(result).values()), {'PASS'})
        self.assertEqual(part(result, 'adc')['inputs']['adc_max_input_dbu'], 11)

    def test_long_cable_lifts_the_treble_and_then_dulls_it(self):
        result = self.assert_preset(LONG)
        load, usual = chain_of(result)['capacitive_load'], chain_of(data())['capacitive_load']
        self.assertEqual(codes(result)['TREBLE_PEAK'], 'WARN')
        self.assertEqual(codes(result)['CAPACITANCE_TOO_HIGH'], 'WARN')
        self.assertGreater(load['response_10khz_db'], 3)
        self.assertLess(load['response_15khz_db'], 0)
        self.assertLess(load['response_20khz_db'], usual['response_20khz_db'])

    def test_mc_with_mc_preamp(self):
        result = self.assert_preset(MC)
        self.assertEqual(set(codes(result).values()), {'PASS'})
        self.assertEqual(chain_of(result)['resistive_load']['load_to_coil_ratio'], 10)

    def test_mc_into_mm_input(self):
        found = codes(self.assert_preset(WRONG))
        self.assertEqual((found['MC_INTO_MM_INPUT'], found['UNDER_GAIN']), ('FAIL', 'FAIL'))
        self.assertEqual(found['MC_LOAD_TOO_HIGH'], 'WARN')

    def test_ported_with_filter(self):
        result = self.assert_preset(FILTERED)
        self.assertEqual(result['sections']['rumble_filter'], 'PASS')
        self.assertEqual(codes(result)['RUMBLE_FILTER_PRESENT'], 'PASS')

    def test_ported_without_filter(self):
        result = self.assert_preset(PORTED)
        self.assertEqual(result['sections'], {'phono_chain': 'WARN', 'phono_stage': 'WARN', 'adc_headroom': 'PASS',
                                              'hum': 'PASS', 'rumble_filter': 'FAIL'})
        self.assertEqual(chain_of(result)['rumble']['highpass_hz'], 20)

    def test_ported_presets_differ_only_in_the_filter(self):
        first, second = (planner.PRESETS[name]['values'] for name in (FILTERED, PORTED))
        self.assertEqual({name for name in first if first[name] != second[name]}, {'has_rumble_filter'})

    def test_heavy_arm(self):
        result = self.assert_preset(HEAVY)
        found = codes(result)
        self.assertEqual((found['ARM_RESONANCE_LOW'], found['RUMBLE_FILTER_MISSING']), ('WARN', 'WARN'))
        self.assertEqual(chain_of(result)['rumble']['highpass_hz'], 18)

    def test_hum_and_clip(self):
        result = self.assert_preset(HUM)
        self.assertEqual(result['sections']['hum'], 'FAIL')
        self.assertEqual(result['sections']['adc_headroom'], 'FAIL')
        self.assertEqual(codes(result)['ADC_CLIPPING'], 'FAIL')
        self.assertEqual(part(result, 'hum')['verdict'], 'high')

    def test_cassette_deck(self):
        result = self.assert_preset(TAPE)
        self.assertEqual(result['sections'], {'adc_headroom': 'PASS', 'hum': 'PASS'})
        self.assertEqual(part(result, 'adc')['source_vrms'], 0.3162)

    def test_balanced_mixer(self):
        result = self.assert_preset(MIXER)
        self.assertEqual(part(result, 'adc')['source_vrms'], 1.228)
        self.assertEqual([item['factor'] for item in part(result, 'hum')['score_factors']], ['long_cable'])

    def test_default(self):
        self.assertEqual(data(), data('--preset', planner.DEFAULT_PRESET))

    def test_values_are_known_options(self):
        for preset in planner.PRESETS.values():
            for name in preset['values']:
                self.assertIn(planner.OPTIONS[name][0], (None, preset['source']), name)

    def test_values_are_within_the_options(self):
        parser = planner.build_parser()
        for key, preset in planner.PRESETS.items():
            for name, value in preset['values'].items():
                if value is not None and type(value) is not bool:
                    parsed = parser.parse_args([f'{planner.option(name)}={value}'])
                    self.assertEqual(getattr(parsed, name), value, (key, name))

    def test_presets_are_not_changed_by_a_plan(self):
        before = json.dumps(planner.PRESETS)
        planner.build_plan(SCARLETT, {'cartridge_type': 'mc_low', 'cable_pf': 1.0})
        self.assertEqual(json.dumps(planner.PRESETS), before)


class ListPresets(Case):
    def test_text(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name, status in EXPECTED.items():
            self.assertIn(f'  {name} [{status}]: ', out)
        self.assertIn('illustrative example values', out)

    def test_json(self):
        code, out, _ = call('--list-presets', '--json')
        listed = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual({name: item['status'] for name, item in listed['presets'].items()}, EXPECTED)
        self.assertEqual(listed['default'], SCARLETT)
        self.assertIs(listed['illustrative_values'], True)

    def test_json_has_the_values(self):
        listed = json.loads(call('--list-presets', '--json')[1])['presets']
        for name, preset in planner.PRESETS.items():
            self.assertEqual(listed[name]['values'], preset['values'])
            self.assertEqual(listed[name]['source'], preset['source'])

    def test_in_a_process(self):
        done = run('--list-presets')
        self.assertEqual((done.returncode, done.stderr, done.stdout), (0, '', call('--list-presets')[1]))

    def test_width(self):
        self.assertLessEqual(max(map(len, text('--list-presets').splitlines())), planner.WIDTH)

    def test_refuses_a_preset(self):
        self.assert_refused('--list-presets', '--preset', UMC, message='--preset')

    def test_refuses_options(self):
        self.assert_refused('--list-presets', '--cable-pf', '0', '--no-near-shop-emi',
                            message='--cable-pf, --near-shop-emi')


class Json(Case):
    def test_fields(self):
        self.assertEqual(set(data()), {
            'schema_version', 'kind', 'read_only', 'status', 'exit_code', 'preset', 'preset_description',
            'illustrative_values', 'source', 'overrides', 'dropped_preset_values', 'inputs', 'sections',
            'analog_audit_status', 'findings', 'recommendations', 'not_judged', 'notes', 'safety_notes', 'reports'})

    def test_header(self):
        result = data()
        self.assertEqual((result['schema_version'], result['kind']), (1, 'turntable_chain_plan'))
        self.assertIs(result['read_only'], True)
        self.assertEqual(result['overrides'], {})
        self.assertEqual(result['dropped_preset_values'], [])

    def test_sections_of_a_turntable(self):
        self.assertEqual(list(data()['sections']),
                         ['phono_chain', 'phono_stage', 'adc_headroom', 'hum', 'rumble_filter'])

    def test_sections_of_a_line_source(self):
        result = data('--preset', TAPE)
        self.assertEqual(list(result['sections']), ['adc_headroom', 'hum'])
        self.assertIsNone(chain_of(result))
        self.assertIsNone(part(result, 'phono'))

    def test_findings(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for item in result['findings']:
                self.assertEqual(set(item), {'section', 'severity', 'code', 'message', 'recommendation'})
                self.assertIn(item['severity'], planner.STATUSES)
                self.assertIn(item['section'], result['sections'])

    def test_every_trouble_has_advice(self):
        for name in EXPECTED:
            result = data('--preset', name)
            listed = {item['text'] for item in result['recommendations']}
            for item in result['findings']:
                if item['severity'] != 'PASS':
                    self.assertIn(item['recommendation'], listed)

    def test_worst_finding_is_the_status_of_the_section(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for section, status in result['sections'].items():
                if (name, section) == (PORTED, 'phono_stage'):      # warns for the filter, judged in rumble_filter
                    continue
                self.assertEqual(max(codes(result, section).values(), key=planner.STATUSES.index), status,
                                 (name, section))

    def test_recommendations_failures_first_and_once(self):
        advice = data('--preset', HUM)['recommendations']
        order = [('FAIL', 'WARN', None).index(item['severity']) for item in advice]
        self.assertEqual(order, sorted(order))
        self.assertEqual(len({item['text'] for item in advice}), len(advice))

    def test_reports_apply_nothing(self):
        reports = data()['reports']
        for report in (*reports.values(), *reports['analog_audit']['sections'].values()):
            self.assertFalse(report['applied'])
            self.assertFalse(report['live_sound_changed'])

    def test_process_prints_the_same(self):
        done = run('--json', '--preset', HUM)
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertEqual(json.loads(done.stdout), data('--preset', HUM))

    def test_not_judged_of_a_line_source(self):
        self.assertIn('the source is not a turntable', ' '.join(data('--preset', TAPE)['not_judged']))

    def test_inputs_have_no_missing_values(self):
        self.assertNotIn(None, data('--preset', MC)['inputs'].values())


class Status(Case):
    """How the sections make the overall status."""

    def test_overall_is_the_worst_section(self):
        for args in (*(('--preset', name) for name in EXPECTED), ('--near-shop-emi',), ('--interface-gain-db', '20')):
            result = data(*args)
            self.assertEqual(result['status'], max(result['sections'].values(), key=planner.STATUSES.index), args)

    def test_high_hum_alone_fails_although_the_audit_warns(self):
        result = data('--near-shop-emi', '--separate-ac-outlets')
        self.assertEqual({name for name, status in result['sections'].items() if status != 'PASS'}, {'hum'})
        self.assertEqual((result['sections']['hum'], result['status']), ('FAIL', 'FAIL'))
        self.assertEqual(result['analog_audit_status'], 'WARN')

    def test_moderate_hum_warns(self):
        result = data('--near-shop-emi')
        self.assertEqual((result['sections']['hum'], result['status']), ('WARN', 'WARN'))

    def test_adc_alone_fails(self):
        result = data('--preset', TAPE, '--source-standard', 'aux_2vrms')
        self.assertEqual(result['sections'], {'adc_headroom': 'FAIL', 'hum': 'PASS'})

    def test_filter_repairs_the_ported_preset(self):
        self.assertEqual(data('--preset', PORTED, '--has-rumble-filter')['status'], 'PASS')

    def test_removing_the_filter_fails(self):
        self.assertEqual(data('--preset', FILTERED, '--no-has-rumble-filter')['status'], 'FAIL')

    def test_audit_is_never_worse_than_the_plan(self):
        for name in EXPECTED:
            result = data('--preset', name)
            order = planner.STATUSES.index
            self.assertLessEqual(order(result['analog_audit_status']), order(result['status']))


class Options(Case):
    def test_every_number_reaches_the_inputs(self):
        for name in NUMBERS:
            source, (low, high, _), _ = planner.OPTIONS[name]
            preset = TAPE if source == 'line' else SCARLETT
            base = planner.PRESETS[preset]['values'].get(name)
            value = (low + (high - low) * 0.3) if base is None else base + 0.01 if base < high else base - 0.01
            value = {'source_vrms': 0.5, 'click_above_peak_db': 3.0, 'compliance_100hz_cu': 9.0,
                     'peak_groove_velocity_cm_s': 31.0, 'adc_max_input_dbu': 20.0}.get(name, value)
            with self.subTest(name):
                self.assert_input(name, value, '--preset', preset, planner.option(name), repr(value))

    def test_every_choice_reaches_the_inputs(self):
        for name in CHOICES:
            source, allowed, _ = planner.OPTIONS[name]
            for value in allowed:
                with self.subTest(name, value=value):
                    self.assert_input(name, value, '--preset', TAPE if source == 'line' else SCARLETT,
                                      planner.option(name), str(value))

    def test_every_flag_reaches_the_inputs(self):
        for name in FLAGS:
            with self.subTest(name):
                self.assert_input(name, True, planner.option(name))
                self.assert_input(name, False, planner.option(name).replace('--', '--no-', 1))

    def test_cartridge_type(self):
        result = data('--cartridge-type', 'mc_high')
        self.assertEqual(chain_of(result)['inputs']['cartridge_type'], 'mc_high')
        self.assertEqual(part(result, 'phono')['inputs']['cartridge_type'], 'mc_high')

    def test_rated_output(self):
        result = data('--rated-output-mv', '4')
        self.assertEqual(chain_of(result)['inputs']['rated_output_mv'], 4)
        self.assertEqual(part(result, 'phono')['inputs']['output_mv_at_5cms'], 4)

    def test_reference_velocity_is_scaled_to_5(self):
        stage = part(data('--reference-velocity-cm-s', '4', '--rated-output-mv', '4'), 'phono')
        self.assertEqual(stage['inputs']['output_mv_at_5cms'], 5)

    def test_preamp_gain_moves_the_adc_level(self):
        low, high = (part(data('--preamp-gain-db', gain), 'adc')['nominal_dbfs'] for gain in ('40', '43'))
        self.assertAlmostEqual(high - low, 3, 5)

    def test_load_resistance(self):
        result = data('--load-resistance-ohm', '3000')
        self.assertEqual(chain_of(result)['inputs']['load_resistance_ohm'], 3000)
        self.assertEqual(codes(result)['LOAD_TOO_LOW'], 'WARN')

    def test_capacitances_add_up(self):
        result = data('--tonearm-wire-pf', '40', '--cable-pf', '60', '--preamp-input-pf', '70')
        self.assertEqual(chain_of(result)['capacitive_load']['total_capacitance_pf'], 170)
        self.assertEqual(part(result, 'phono')['total_capacitance_pf'], 170)

    def test_very_high_capacitance_dulls_15_khz(self):
        self.assertEqual(codes(data('--cable-pf', '700'))['TREBLE_ROLLOFF'], 'WARN')

    def test_recommended_range(self):
        result = data('--recommended-min-pf', '230', '--recommended-max-pf', '260')
        self.assertEqual(codes(result)['CAPACITANCE_TOO_LOW'], 'WARN')
        self.assertEqual(part(result, 'phono')['inputs']['recommended_load_pf'], [230, 260])

    def test_interface_changes_both_full_scales(self):
        result = data('--interface', 'umc1820')
        self.assertEqual(chain_of(result)['inputs']['interface'], 'umc1820')
        self.assertEqual(part(result, 'adc')['inputs']['adc_max_input_dbu'], 11)

    def test_adc_maximum_goes_before_the_interface(self):
        result = data('--adc-max-input-dbu', '15', '--interface', 'umc1820')
        self.assertEqual(chain_of(result)['inputs']['adc_full_scale_dbu'], 15)
        self.assertEqual(part(result, 'adc')['inputs']['adc_max_input_dbu'], 15)

    def test_negative_adc_maximum(self):
        self.assert_input('adc_max_input_dbu', -5, '--adc-max-input-dbu', '-5')

    def test_pad_and_gain_are_seen_by_both_advisors(self):
        for args in (('--input-pad-db', '6'), ('--interface-gain-db', '4'),
                     ('--input-pad-db', '10', '--interface-gain-db', '3', '--adc-max-input-dbu', '12')):
            with self.subTest(args):
                result = data(*args)
                self.assertAlmostEqual(chain_of(result)['gain']['nominal_dbfs'], part(result, 'adc')['nominal_dbfs'], 5)
                self.assertAlmostEqual(chain_of(result)['headroom']['adc_peak_dbfs'],
                                       part(result, 'adc')['peak_dbfs'], 5)

    def test_target_nominal_reaches_both(self):
        result = data('--target-nominal-dbfs', '-20')
        self.assertEqual(chain_of(result)['inputs']['nominal_headroom_dbfs'], -20)
        self.assertEqual(part(result, 'adc')['inputs']['target_nominal_dbfs'], -20)

    def test_dynamic_range(self):
        first, second = (part(data('--adc-dynamic-range-db', value), 'adc')['estimated_snr_db']
                         for value in ('100', '110'))
        self.assertAlmostEqual(second - first, 10)

    def test_tonearm(self):
        result = data('--tonearm-effective-mass-g', '25', '--cartridge-mass-g', '10', '--mounting-hardware-g', '1',
                      '--compliance-cu', '20')
        self.assertEqual(chain_of(result)['tonearm']['total_effective_mass_g'], 36)
        self.assertEqual(codes(result)['ARM_RESONANCE_LOW'], 'FAIL')

    def test_stiff_cartridge(self):
        self.assertEqual(codes(data('--compliance-cu', '5'))['ARM_RESONANCE_HIGH'], 'FAIL')

    def test_compliance_at_100_hz_replaces_the_other(self):
        result = data('--compliance-100hz-cu', '10')
        self.assertEqual(result['dropped_preset_values'], ['compliance_cu'])
        self.assertTrue(chain_of(result)['tonearm']['compliance_estimated_from_100hz'])
        self.assertIn('(estimated from 100 Hz)', words(text('--compliance-100hz-cu', '10')))

    def test_subwoofer_type(self):
        result = data('--subwoofer-type', 'ported')
        self.assertEqual(result['status'], 'FAIL')
        self.assertTrue(part(result, 'phono')['inputs']['has_ported_sub'])
        self.assertEqual(data('--subwoofer-type', 'none')['status'], 'PASS')

    def test_limiter_of_the_proposal(self):
        rumble = chain_of(data('--preset', PORTED, '--limiter-dbfs', '-3'))['rumble']
        self.assertEqual(rumble['camilladsp_filters']['phono_limiter']['parameters']['clip_limit'], -3)

    def test_clicks(self):
        self.assertEqual(codes(data('--click-above-peak-db', '3'))['CLICKS_OK'], 'PASS')
        self.assertEqual(codes(data('--click-above-peak-db', '20'))['CLICK_ADC_CLIPPING'], 'WARN')

    def test_low_peak_velocity_warns(self):
        self.assertEqual(codes(data('--peak-groove-velocity-cm-s', '20'))['PEAK_VELOCITY_LOW'], 'WARN')

    def test_target_line_standard(self):
        stage = part(data('--target-line-standard', 'consumer_minus10dbv'), 'phono')
        self.assertEqual(stage['inputs']['target_line_standard'], 'consumer_minus10dbv')
        self.assertEqual(stage['checks'][0]['status'], 'warn')

    def test_missing_ground_wire(self):
        result = data('--no-has-phono-ground-wire')
        self.assertIn('missing_phono_ground', [item['factor'] for item in part(result, 'hum')['score_factors']])
        self.assertEqual(result['sections']['hum'], 'WARN')

    def test_ground_wire_does_not_matter_after_the_preamp(self):
        self.assertEqual(data('--no-has-phono-ground-wire', '--no-is-phono-run')['sections']['hum'], 'PASS')

    def test_mains(self):
        report = part(data('--mains-hz', '50'), 'hum')
        self.assertEqual((report['hum_fundamental_hz'], report['hum_harmonics_hz']), (50, [100, 150]))

    def test_balanced_cable_lowers_the_risk(self):
        first, second = (part(data('--preset', HUM, '--connection-type', kind), 'hum')['risk_score']
                         for kind in ('unbalanced_rca', 'balanced_xlr'))
        self.assertEqual(first - second, 2)

    def test_source_vrms_replaces_the_standard(self):
        result = data('--preset', TAPE, '--source-vrms', '0.5')
        self.assertEqual(result['dropped_preset_values'], ['source_standard'])
        self.assertEqual(part(result, 'adc')['source_vrms'], 0.5)

    def test_new_cartridge_drops_the_old_coil(self):
        result = data('--cartridge-type', 'mc_low', '--coil-resistance-ohm', '12')
        self.assertEqual(result['dropped_preset_values'],
                         ['coil_inductance_mh', 'recommended_min_pf', 'recommended_max_pf'])
        self.assertEqual(part(result, 'phono')['inputs']['coil_impedance_ohm'], 12)

    def test_same_cartridge_drops_nothing(self):
        self.assertEqual(data('--cartridge-type', 'mm')['dropped_preset_values'], [])

    def test_moving_iron_counts_as_mm_in_the_phono_stage(self):
        result = data('--cartridge-type', 'mi')
        self.assertEqual(chain_of(result)['inputs']['cartridge_type'], 'mi')
        self.assertEqual(part(result, 'phono')['inputs']['cartridge_type'], 'mm')
        self.assertIn('moving iron', ' '.join(result['notes']))

    def test_dropped_values_are_not_judged(self):
        missing = ' '.join(data('--cartridge-type', 'mi')['not_judged'])
        for name in ('resistive_load', 'treble_response', 'capacitance'):
            self.assertIn(name, missing)

    def test_overrides_have_the_preset_value(self):
        result = data('--cable-pf', '120', '--click-above-peak-db', '3')
        self.assertEqual(result['overrides'], {'cable_pf': {'preset': 90, 'value': 120},
                                               'click_above_peak_db': {'preset': None, 'value': 3}})

    def test_zero_is_an_override(self):
        self.assert_input('cable_pf', 0, '--cable-pf', '0')

    def test_cable_length_leaves_the_capacitance(self):
        self.assertEqual(chain_of(data('--cable-length-m', '20')), chain_of(data()))


class Boundaries(Case):
    """Values on the limits of the advisors and just beyond."""

    def adc(self, peak):
        nominal = part(data('--preset', TAPE), 'adc')['nominal_dbfs']
        return data('--preset', TAPE, '--crest-db', repr(round(peak - nominal, 6)))['sections']['adc_headroom']

    def test_peak_at_minus_3(self):
        self.assertEqual((self.adc(-3.0), self.adc(-2.99)), ('PASS', 'WARN'))

    def test_peak_at_minus_1(self):
        self.assertEqual((self.adc(-1.0), self.adc(-0.99)), ('WARN', 'FAIL'))

    def test_cable_of_3_and_7_m(self):
        for length, score in (('3', 2), ('3.01', 3), ('7', 3), ('7.01', 4)):
            with self.subTest(length):
                self.assertEqual(part(data('--cable-length-m', length), 'hum')['risk_score'], score)

    def test_overload_margin_of_12_and_18_db(self):
        for overload, status in (('19.8', 'fail'), ('20', 'warn'), ('39.7', 'warn'), ('39.8', 'pass')):
            with self.subTest(overload):
                stage = part(data('--preamp-input-overload-mv', overload), 'phono')
                self.assertEqual({item['name']: item['status'] for item in stage['checks']}['overload_margin'], status)

    def test_capacitance_at_the_maximum(self):
        self.assertEqual(codes(data('--cable-pf', '170'))['CAPACITANCE_OK'], 'PASS')
        self.assertEqual(codes(data('--cable-pf', '170.1'))['CAPACITANCE_TOO_HIGH'], 'WARN')

    def test_load_ratio_of_5_and_2(self):
        for ohm, status in (('50', 'PASS'), ('49.9', 'WARN'), ('20', 'WARN'), ('19.9', 'FAIL')):
            with self.subTest(ohm):
                found = codes(data('--preset', MC, '--load-resistance-ohm', ohm))
                self.assertEqual(found.get('LOAD_OK') or found['LOAD_TOO_LOW'], status)

    def test_limits_of_every_number(self):
        parser = planner.build_parser()
        for name in NUMBERS:
            low, high, _ = planner.OPTIONS[name][1]
            for value in (low, high):
                self.assertEqual(getattr(parser.parse_args([f'{planner.option(name)}={value!r}']), name), value)

    def test_beyond_the_limits_of_every_number(self):
        for name in NUMBERS:
            low, high, _ = planner.OPTIONS[name][1]
            for value in (low - 0.001, high + 0.001):
                with self.subTest(name, value=value):
                    self.assert_refused(f'{planner.option(name)}={value:.10f}', message=planner.option(name))


class Advisors(Case):
    """The plan shows what the advisors return for the same values, called here with values written out by hand."""

    CHAIN = {'cartridge_type': 'mm', 'rated_output_mv': 5.0, 'reference_velocity_cm_s': 5.0, 'preamp_gain_db': 44.0,
             'interface': 'scarlett_2i2', 'nominal_headroom_dbfs': -18.0, 'coil_inductance_mh': 450.0,
             'coil_resistance_ohm': 800.0, 'load_resistance_ohm': 47000.0, 'tonearm_wire_pf': 30.0, 'cable_pf': 90.0,
             'preamp_input_pf': 100.0, 'recommended_min_pf': 150.0, 'recommended_max_pf': 300.0,
             'preamp_input_overload_mv': 100.0, 'peak_groove_velocity_cm_s': 30.0, 'tonearm_effective_mass_g': 10.0,
             'cartridge_mass_g': 6.0, 'mounting_hardware_g': 0.5, 'compliance_cu': 16.0, 'subwoofer_type': 'sealed',
             'has_rumble_filter': False, 'limiter_dbfs': -1.0}

    def test_phono_chain(self):
        self.assertEqual(chain_of(data()), phono.audit_phono_chain(**self.CHAIN).to_dict())

    def test_phono_chain_with_overrides(self):
        expected = phono.audit_phono_chain(**{**self.CHAIN, 'cable_pf': 400.0, 'preamp_gain_db': 50.0,
                                              'interface': 'umc1820', 'subwoofer_type': 'ported'})
        self.assertEqual(chain_of(data('--cable-pf', '400', '--preamp-gain-db', '50', '--interface', 'umc1820',
                                       '--subwoofer-type', 'ported')), expected.to_dict())

    def test_phono_stage(self):
        self.assertEqual(part(data(), 'phono'), analog.plan_phono_stage({
            'cartridge_type': 'mm', 'output_mv_at_5cms': 5.0, 'target_line_standard': 'pro_plus4dbu',
            'recommended_load_pf': [150.0, 300.0], 'tonearm_cable_pf': 120.0, 'preamp_input_pf': 100.0,
            'preamp_gain_db': 44.0, 'preamp_overload_mv_1khz': 100.0, 'has_ported_sub': False,
            'has_subsonic_filter': False}))

    def test_adc_of_a_turntable(self):
        chain = phono.audit_phono_chain(**self.CHAIN)
        self.assertEqual(part(data(), 'adc'), analog.evaluate_adc_headroom({
            'source_nominal_vrms': chain.gain.nominal_vrms, 'source_peak_crest_db': phono.groove_boost_db(30, 5),
            'adc_max_input_dbu': 22.0, 'adc_dynamic_range_db': 110.0, 'target_nominal_dbfs': -18.0}))

    def test_adc_of_a_line_source(self):
        self.assertEqual(part(data('--preset', TAPE), 'adc'), analog.evaluate_adc_headroom({
            'source_standard': 'consumer_minus10dbv', 'source_peak_crest_db': 12.0, 'adc_max_input_dbu': 11.0}))

    def test_hum(self):
        self.assertEqual(part(data('--preset', HUM), 'hum'), analog.evaluate_ground_loop_and_hum({
            'connection_type': 'unbalanced_rca', 'cable_length_m': 9.0, 'separate_ac_outlets': True,
            'near_shop_emi': True, 'is_phono_run': False, 'has_phono_ground_wire': True}))

    def test_audit(self):
        for name in EXPECTED:
            with self.subTest(name):
                source, values, _, _ = planner.plan_inputs(name, {})
                chain = (phono.audit_phono_chain(**planner.phono_arguments(values)) if source == 'turntable' else None)
                expected = analog.audit_analog_input_plan(planner.analog_spec(source, values, chain))
                result = data('--preset', name)
                self.assertEqual(result['reports']['analog_audit'], expected)
                self.assertEqual(result['analog_audit_status'], expected['status'].upper())

    def test_section_statuses(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for section, key in (('phono_stage', 'phono'), ('adc_headroom', 'adc'), ('hum', 'hum')):
                if section in result['sections']:
                    self.assertEqual(result['sections'][section], part(result, key)['status'].upper())

    def test_limits_are_those_of_the_advisors(self):
        self.assertEqual(planner.OPTIONS['cable_pf'][1], phono.LIMITS['cable_pf'])
        self.assertEqual(planner.OPTIONS['input_pad_db'][1][:2], analog.ADC_LIMITS['input_pad_db'])
        self.assertEqual(planner.OPTIONS['cable_length_m'][1][:2], analog.HUM_LIMITS['cable_length_m'])

    def test_every_field_of_the_phono_chain_can_be_set(self):
        fields = set(phono.PhonoChain.__dataclass_fields__) - {'target', 'adc_full_scale_dbu', 'nominal_headroom_dbfs'}
        self.assertLessEqual(fields, set(planner.OPTIONS))


class Text(Case):
    def test_headings(self):
        lines = text('--preset', HUM).splitlines()
        for heading in ('Phono chain: FAIL (phono stage: WARN)', 'ADC headroom: FAIL', 'Hum: FAIL', 'Findings:',
                        'Recommendations:', 'Not judged:', 'Notes:', 'OVERALL STATUS: FAIL'):
            self.assertIn(heading, lines)

    def test_rows_of_the_phono_chain(self):
        out = text()
        for title in ('Cartridge', 'Gain', 'Output', 'Resistive load', 'Capacitive load', 'Treble', 'Preamp headroom',
                      'Tonearm', 'Rumble'):
            self.assertRegex(out, rf'(?m)^  {title} +\S')

    def test_line_source_has_no_phono_chain(self):
        self.assertNotIn('\nPhono chain', text('--preset', TAPE))

    def test_notes(self):
        for name in EXPECTED:
            out = words(text('--preset', name))
            self.assertIn('illustrative example values', out)
            self.assertIn('Read-only: nothing was changed.', out)
            self.assertIn('never disconnect the safety ground', out)

    def test_every_finding_and_advice_is_shown(self):
        for name in EXPECTED:
            result, out = data('--preset', name), words(text('--preset', name))
            for item in result['findings']:
                self.assertIn(words(f"[{item['severity']}] {item['section']} {item['code']}: {item['message']}"), out)
            for item in result['recommendations']:
                self.assertIn(words(item['text']), out)
            for item in result['not_judged']:
                self.assertIn(words(item), out)

    def test_overrides(self):
        out = text('--cable-pf', '120', '--near-shop-emi', '--click-above-peak-db', '3')
        self.assertIn('  --cable-pf: 120 (preset: 90)\n', out)
        self.assertIn('  --near-shop-emi: yes (preset: no)\n', out)
        self.assertIn('  --click-above-peak-db: 3 (preset: not given)\n', out)

    def test_no_overrides(self):
        self.assertNotIn('Overrides:', text())

    def test_dropped_values(self):
        self.assertIn('Dropped from the preset: coil_inductance_mh', text('--cartridge-type', 'mi'))

    def test_filter_proposal(self):
        self.assertIn('high-pass 20 Hz, order 4, limiter -1 dBFS (never applied)', words(text('--preset', PORTED)))
        self.assertNotIn('proposal:', text('--preset', FILTERED))

    def test_width(self):
        for args in (*(('--preset', name) for name in EXPECTED), ('--cartridge-type', 'mc_low'),
                     ('--compliance-100hz-cu', '9.123456', '--cable-pf', '1234.56789')):
            with self.subTest(args):
                self.assertLessEqual(max(map(len, text(*args).splitlines())), planner.WIDTH)


class Invalid(Case):
    def test_in_a_process(self):
        for args in (('--preset', 'nope'), ('--cable-pf', 'nan'), ('--input-pad-db', '60'),
                     ('--crest-db', '5', '--json'), ('--nope',)):
            with self.subTest(args):
                done = run(*args)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, ERROR)

    def test_not_finite(self):
        for name in NUMBERS:
            for value in ('nan', 'inf', '-inf', '1e999'):
                with self.subTest(name, value=value):
                    self.assert_refused(f'{planner.option(name)}={value}', message=planner.option(name))

    def test_not_a_number(self):
        for value in ('', 'abc', '1_0', '0x10', '\u0663', 'a\nb', '1,5'):
            with self.subTest(value):
                self.assert_refused(f'--cable-pf={value}', message='--cable-pf')

    def test_unknown_choices(self):
        for name in ('preset', *CHOICES):
            with self.subTest(name):
                self.assert_refused(planner.option(name), '7', message=planner.option(name))

    def test_unknown_arguments(self):
        for args in (('--nope',), ('extra',), ('--cable', '70'), ('--cable-pf',), ('--jso',),
                     ('--has-rumble-filter=yes',)):
            with self.subTest(args):
                self.assert_refused(*args)

    def test_turntable_options_for_a_line_source(self):
        for args in (('--cable-pf', '10'), ('--cartridge-type', 'mm'), ('--has-rumble-filter',),
                     ('--no-is-phono-run',)):
            with self.subTest(args):
                self.assert_refused('--preset', TAPE, *args, message='only applies to a turntable source')

    def test_line_options_for_a_turntable(self):
        for args in (('--source-standard', 'aux_1vrms'), ('--source-vrms', '1'), ('--crest-db', '12')):
            with self.subTest(args):
                self.assert_refused(*args, message='only applies to a line source')

    def test_options_that_exclude_each_other(self):
        self.assert_refused('--preset', TAPE, '--source-standard', 'aux_1vrms', '--source-vrms', '1',
                            message='cannot be combined')
        self.assert_refused('--compliance-cu', '10', '--compliance-100hz-cu', '10', message='cannot be combined')

    def test_minimum_above_maximum(self):
        self.assert_refused('--recommended-min-pf', '301', message='recommended_min_pf')

    def test_pad_beyond_the_full_scale(self):
        self.assert_refused('--input-pad-db', '19', message='--input-pad-db')
        self.assert_input('input_pad_db', 18, '--input-pad-db', '18')      # 40 dBu, the most the advisor takes

    def test_peak_velocity_below_the_reference(self):
        self.assert_refused('--reference-velocity-cm-s', '10', '--peak-groove-velocity-cm-s', '9',
                            message='peak_groove_velocity_cm_s')

    def test_names_of_the_analog_advisor_are_translated(self):
        self.assert_refused('--cable-pf', '1990', message='tonearm_wire_pf + cable_pf: must be')
        self.assert_refused('--rated-output-mv', '0.01', '--preamp-gain-db', '0',
                            message='nominal level at the ADC input')

    def test_build_plan_raises(self):
        with self.assertRaises(planner.PlanInputError):
            planner.build_plan(TAPE, {'cable_pf': 1.0})


class Help(Case):
    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for flag in ('--preset', '--list-presets', '--json', *map(planner.option, planner.OPTIONS), *EXPECTED):
            self.assertIn(flag, out)
        self.assertIn('exit status', out)

    def test_help_in_a_process(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))

    def test_docstring_has_the_rules(self):
        for section in data()['sections']:
            self.assertIn(section, planner.__doc__)
        self.assertIn('a high hum risk FAILS here', planner.__doc__)


class ReadOnly(Case):
    def test_imports(self):
        found = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module)
        self.assertEqual(found, {'argparse', 'garage_audio', 'json', 'pathlib', 're', 'sys', 'textwrap'})

    def test_no_math_of_its_own(self):
        """No power, logarithm or square root: levels and resonances come from the advisors."""
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        self.assertFalse([node for node in ast.walk(tree) if isinstance(node, ast.Pow)])
        self.assertFalse({node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)} & {'log10', 'sqrt'})

    def test_opens_nothing(self):
        refuse = mock.Mock(side_effect=AssertionError('not read-only'))
        with mock.patch('builtins.open', refuse), mock.patch('socket.socket', refuse), \
                mock.patch('subprocess.Popen', refuse), mock.patch.object(Path, 'write_text', refuse), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(planner.main(['--preset', LONG]), 0)

    def test_runs_elsewhere_and_leaves_no_file(self):
        with tempfile.TemporaryDirectory() as folder:
            done = run('--json', cwd=folder)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(json.loads(done.stdout), data())
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_goes_through_the_advisors(self):
        with mock.patch.object(phono, 'audit_phono_chain', wraps=phono.audit_phono_chain) as chain, \
                mock.patch.object(analog, 'audit_analog_input_plan', wraps=analog.audit_analog_input_plan) as audit:
            planner.build_plan(SCARLETT)
        chain.assert_called_once()
        audit.assert_called_once()


if __name__ == '__main__':
    unittest.main()
