"""Offline room report for a 2-car garage: modes, boundary nulls, decay, and a cut-only correction plan.

    PYTHONPATH=. python3 examples/python-sdk/01_room_audit_report.py [measurement.json]

Read-only: it plays nothing, writes nothing and applies nothing. The default measurement is synthetic example data.
Exit status: 0 = the plan only cuts, 1 = a safety invariant failed, 2 = the measurement cannot be used.
"""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # so that it also runs from another directory

from garage_audio.room_acoustics import analyze_room_modes, analyze_sbir, recommend_placement
from garage_audio.room_decay import recommend_treatments
from garage_audio.target_curves import (MAX_MEASUREMENT_BYTES, TargetCurveError, list_builtin_curves, load_measurement,
                                        read_json_file, synthesize_cut_only_peq)

EXAMPLE = ROOT / 'examples' / 'measurements' / 'example-2car-garage-raw.json'
TARGET_ID = 'harman-garage'

# Replace these with your own tape measurements, in metres.
ROOM = {'length_m': 6.1, 'width_m': 6.1, 'height_m': 2.7}
SPEAKER = {'front_wall_m': 0.6, 'side_wall_m': 1.2}  # from the acoustic centre of the speaker
SPEAKER_HEIGHT_M = 1.0
LISTENER_FROM_FRONT_M = 3.6


def section(title):
    print(f'\n== {title} ==')


def report_modes():
    section('Room modes')
    modes = analyze_room_modes(**ROOM)
    print(f"Room              {ROOM['length_m']} x {ROOM['width_m']} x {ROOM['height_m']} m, {modes['volume_m3']:.1f} m3")
    print(f"Modes to {modes['max_freq_hz']:.0f} Hz   {modes['mode_count']}, the lowest at {modes['lowest_mode_hz']:.1f} Hz")
    print(f"Schroeder         {modes['schroeder']['frequency_hz']:.0f} Hz ({modes['schroeder']['rt60_source']})")
    for cluster in modes['axial_clusters'][:3]:
        print(f"Axial modes       {' and '.join(cluster['modes'])} near {cluster['frequencies_hz'][0]:.1f} Hz")
    for warning in modes['ratio_warnings']:
        print(f"Warning           {warning['message']}")


def report_boundaries():
    section('Boundary interference (SBIR) and placement')
    sbir = analyze_sbir(**SPEAKER, floor_m=SPEAKER_HEIGHT_M)
    for item in sbir['boundaries']:
        print(f"{item['boundary']:<17} {item['distance_m']:.2f} m: first null at {item['null_hz']:.1f} Hz")
    placement = recommend_placement(**ROOM, **SPEAKER, listener_from_front_m=LISTENER_FROM_FRONT_M)
    for item in placement['suggestions']:
        print(f"- {item['title']}")
    print(sbir['safety_rule'])


def report_decay():
    section('Decay (RT60)')
    decay = recommend_treatments(**ROOM, room_type='garage')  # no impulse response: estimated from the surfaces
    target = decay['target']
    print(f"Estimated RT60    {decay['broadband']['rt60_s']:.2f} s in the mid bands ({decay['source']})")
    print(f"Target            {target['rt60_min_s']:.1f} to {target['rt60_max_s']:.1f} s: {target['broadband_status']}")
    for item in decay['treatments']:
        area = f", {item['area_m2']} m2" if item.get('area_m2') else ''
        print(f"- {item['title']}{area}")
    after = decay['estimated_result']['after']['eyring']['broadband_rt60_s']
    print(f'After treatment   {after:.2f} s (estimate)')
    return decay


def report_correction(path):
    section('Cut-only correction')
    freqs_hz, levels_db = load_measurement(read_json_file(path, 'measurement', MAX_MEASUREMENT_BYTES))
    plan = synthesize_cut_only_peq(freqs_hz, levels_db, TARGET_ID)
    name = next(curve['name'] for curve in list_builtin_curves() if curve['id'] == TARGET_ID)
    print(f'Measurement       {Path(path).name}, {len(freqs_hz)} points')
    print(f'Target            {name} ({TARGET_ID})')
    for band in plan['bands']:
        print(f"Cut               {band['freq_hz']:7.1f} Hz  {band['gain_db']:6.2f} dB  Q {band['q']:.2f}")
    if not plan['bands']:
        print('Cut               none needed')
    print(f"Highest peak      {plan['max_peak_before_db']:+.2f} -> {plan['max_peak_after_db']:+.2f} dB (predicted)")
    print(f"RMS error         {plan['before_rms_error_db']:.2f} -> {plan['after_rms_error_db']:.2f} dB (predicted)")
    return plan


def broken_invariants(plan, decay):
    """What must never happen. The gains are read again here instead of trusting only the flag of the planner."""
    gains = [band['gain_db'] for band in plan['bands']]
    gains += [item['parameters']['gain'] for item in plan['camilladsp_filters']]
    found = []
    if not all(gain <= 0 for gain in gains):  # "not <=" also catches NaN
        found.append('a correction filter boosts')
    if plan['safety_checks']['cut_only_verified'] is not True:
        found.append('the planner did not verify that the plan only cuts')
    if not decay['max_recommended_eq_gain_db'] <= 0:
        found.append('the decay advice allows an EQ boost')
    return found


def main():
    parser = argparse.ArgumentParser(description='Offline room report with a cut-only correction plan.')
    parser.add_argument('measurement', nargs='?', default=EXAMPLE,
                        help='JSON with freqs_hz and db (default: the synthetic 2-car garage example)')
    args = parser.parse_args()

    print('Room audit report. Read-only: nothing is played or applied.')
    report_modes()
    report_boundaries()
    decay = report_decay()
    try:
        plan = report_correction(args.measurement)
    except TargetCurveError as error:
        print(f'Cannot use the measurement: {error}', file=sys.stderr)
        return 2

    section('Safety')
    found = broken_invariants(plan, decay)
    for text in found:
        print(f'FAILED: {text}')
    print(f"cut_only_verified {plan['safety_checks']['cut_only_verified']}")
    print(f"Result            {'FAIL' if found else 'PASS: every gain is at or below 0 dB'}")
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
