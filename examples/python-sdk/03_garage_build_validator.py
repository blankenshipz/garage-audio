"""Safety gate for a garage build: mounts, stands, vibration isolation and a CamillaDSP configuration.

    PYTHONPATH=. python3 examples/python-sdk/03_garage_build_validator.py [--config config.json] [--speaker-mode 2.1]

Made as a template for CI: keep your build in BUILD below, and let the exit status decide.

Read-only: it plays nothing, writes nothing and applies nothing. The default configuration is synthetic example data.
Exit status: 0 = every check passed (warnings are printed), 1 = a check failed or something could not be checked.
"""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # so that it also runs from another directory

from garage_audio.dsp_linter import SPEAKER_MODES, lint_dsp_config
from garage_audio.mounting_advisor import audit_mounting_plan, evaluate_stand_stability, evaluate_wall_mount
from garage_audio.vibration_advisor import audit_vibration_plan, design_isolation_mount, evaluate_structure_rattle

EXAMPLE = ROOT / 'examples' / 'measurements' / 'example-2car-garage-tuned-camilladsp.json'

# Replace these with your own build. A misspelled field is refused, not ignored.
BUILD = {
    'wall_mount': {
        'speaker_mass_kg': 8, 'cantilever_arm_m': 0.22, 'bolt_vertical_spacing_m': 0.2, 'top_fastener_count': 2,
        'total_fastener_count': 4, 'substrate': 'wood_stud', 'fastener_size': 'lag_5/16', 'has_safety_tether': True,
    },
    'stand': {
        'speaker_mass_kg': 8, 'stand_mass_kg': 18, 'speaker_cg_height_m': 1.0, 'stand_cg_height_m': 0.25,
        'base_type': 'square_plate', 'base_radius_m': 0.3,  # half the side of the plate
    },
    'sub_isolation': {
        'enclosure_mass_kg': 30, 'num_mounts': 4, 'mount_type': 'sorbothane', 'static_deflection_mm': 2.0,
        'unloaded_height_mm': 25, 'enclosure_height_mm': 450, 'base_width_mm': 400, 'min_operating_hz': 20,
    },
    'rattle': {
        'floor_structure': 'concrete_slab_on_grade', 'sub_peak_spl_db': 98, 'isolation_used': True,
        'rattle_sources': ['garage_door_track', 'metal_shelving'],
    },
}


class Gate:
    """Collects the checks. Only a clear yes passes."""

    def __init__(self):
        self.failed, self.warned = [], []

    def check(self, name, evaluate, audit):
        """Evaluate one part of the build, then audit the result.

        Both answers count. ``ok`` of the result says that the design is within its limits. ``ok`` of the audit says that the
        result is genuine: an honest report about a dangerous mount passes the audit.
        """
        try:
            result = evaluate()
            report = audit(result)
        except ValueError as error:  # the advisors refuse unusable input with a ValueError
            self.record(name, False, violations=[f'refused: {error}'])
            return None
        good = result.get('ok') is True and report.get('ok') is True and result.get('applied') is False
        self.record(name, good, result['violations'] + report['violations'], result['warnings'], result['applied'])
        return result

    def record(self, name, good, violations=(), warnings=(), applied=None):
        if not good:
            self.failed.append(name)
        elif warnings:
            self.warned.append(name)
        print(f"{name:<14} {'FAIL' if not good else 'warn' if warnings else 'pass'}   applied: {applied}")
        for text in (*violations, *warnings):
            print(f'  * {text}')


def check_structure(gate):
    print('\n== Mounts and stands ==')
    for name, function in (('wall_mount', evaluate_wall_mount), ('stand', evaluate_stand_stability)):
        payload = BUILD[name]
        result = gate.check(name, lambda: function(payload), lambda made: audit_mounting_plan(
            {'function': function.__name__, 'payload': payload}, made))
        if result and name == 'wall_mount':
            print(f"  governing safety factor {result['governing_safety_factor']:.1f}, minimum {result['minimum_safety_factor']:.0f}")
        elif result:
            print(f"  tip-over safety factor {result['tip_over_safety_factor']}, minimum {result['minimum_safety_factor']}, "
                  f"tips at {result['static_tilt_angle_deg']:.1f} degrees")


def check_vibration(gate):
    print('\n== Vibration ==')
    payload = BUILD['sub_isolation']
    mount = gate.check('sub_isolation', lambda: design_isolation_mount(payload), lambda made: audit_vibration_plan(payload, made))
    rattle = dict(BUILD['rattle'])
    if mount:
        print(f"  natural frequency {mount['natural_frequency_hz']:.1f} Hz, isolates above {mount['isolation_start_hz']:.1f} Hz")
        rattle['natural_frequency_hz'] = mount['natural_frequency_hz']
    result = gate.check('rattle', lambda: evaluate_structure_rattle(rattle), lambda made: audit_vibration_plan(rattle, made))
    if result:
        print(f"  through the air, so mounts do not help: {', '.join(result['airborne_sources']) or 'none'}")


def check_dsp(gate, path, speaker_mode):
    print('\n== DSP configuration ==')
    try:
        config = json.loads(Path(path).read_bytes())
    except (OSError, ValueError, RecursionError) as error:
        gate.record('dsp_config', False, violations=[f'cannot be read as JSON: {type(error).__name__}'])
        return
    lint = lint_dsp_config(config, speaker_mode=speaker_mode)
    good = lint['safe'] is True and lint['ok'] is True and lint['applied'] is False
    gate.record('dsp_config', good, lint['violations'], lint['warnings'], lint['applied'])
    for item in lint['checks']:
        print(f"  {item['name']:<17} {item['status']}")


def main():
    parser = argparse.ArgumentParser(description='Safety gate for a garage build.')
    parser.add_argument('--config', default=EXAMPLE, help='CamillaDSP configuration as JSON (default: the synthetic example)')
    parser.add_argument('--speaker-mode', default='2.1', choices=SPEAKER_MODES)
    args = parser.parse_args()

    print('Garage build validator. Read-only: nothing is played or applied.')
    gate = Gate()
    check_structure(gate)
    check_vibration(gate)
    check_dsp(gate, args.config, args.speaker_mode)

    print('\n== Result ==')
    if gate.failed:
        print(f"FAIL: {', '.join(gate.failed)}")
        return 1
    print(f"PASS{': look at the warnings of ' + ', '.join(gate.warned) if gate.warned else ''}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
