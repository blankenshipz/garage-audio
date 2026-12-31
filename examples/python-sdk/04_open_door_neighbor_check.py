"""Music with the garage door open: driveway level, neighbor spill, shop noise and the noise dose of a day.

    PYTHONPATH=. python3 examples/python-sdk/04_open_door_neighbor_check.py

A planning report, not a gate: a level over the limit or a loud tool is a finding, and the exit status stays 0. For a
gate, let the ``status`` of the results decide as well, as 03_garage_build_validator.py does with ``ok``.

Read-only: it plays nothing, writes nothing and applies nothing. The levels are examples, not measurements.
Exit status: 0 = every report is genuine and only cuts, 1 = an audit or an invariant failed.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # so that it also runs from another directory

from garage_audio.noise_floor_advisor import audit_noise_plan, compute_session_exposure, evaluate_noise_floor
from garage_audio.open_door_advisor import audit_open_door_plan, evaluate_driveway_spill, evaluate_open_door_coverage

# Replace these with your own garage, distances and levels.
COVERAGE = {
    'length_m': 6.1, 'width_m': 6.1, 'height_m': 2.7, 'door_width_m': 4.9, 'door_height_m': 2.1, 'indoor_spl_dba': 80,
    'driveway_distance_m': 6, 'target_driveway_spl_dba': 68, 'headroom_db': 10, 'speaker_orientation': 'facing_outward',
}
FENCE = {
    'neighbor_distance_m': 20, 'barrier_height_m': 1.8, 'source_height_m': 1.2, 'receiver_height_m': 1.5,
    'source_to_barrier_m': 10,
}
NOISE = {'preset': 'box_fan', 'target_listening_dba': 78, 'session_minutes': 120}
SHOP_DAY = {'segments': [
    {'label': 'table saw', 'minutes': 30, 'level_dba': 100, 'hearing_protection_nrr': 27},
    {'label': 'music with the fan on', 'minutes': 120, 'preset': 'box_fan', 'music_dba': 78},
]}

failures = []


def section(title):
    print(f'\n== {title} ==')


def verify(name, result, report, trims):
    """The invariants: the audit confirms the report, nothing was applied, and no trim is a boost."""
    if report.get('ok') is not True:
        failures.append(f'{name}: the audit refused the report')
    if result.get('applied') is not False or result.get('live_sound_changed') is not False:
        failures.append(f'{name}: the report does not say that nothing was applied')
    if not all(trim <= 0 for trim in trims):
        failures.append(f'{name}: a trim is a boost')
    print(f"Verdict           {result['status']}, audit: {report['status']}, applied: {result['applied']}")
    for text in result.get('violations', []) + result['warnings']:
        print(f'  * {text}')


def driveway():
    section('Driveway with the door open')
    result = evaluate_open_door_coverage(**COVERAGE)
    print(f"At {COVERAGE['driveway_distance_m']} m            {result['predicted_driveway_spl_dba']:.1f} dBA, "
          f"wanted {COVERAGE['target_driveway_spl_dba']} dBA")
    print(f"Missing           {result['required_gain_db']:.1f} dB of {COVERAGE['headroom_db']} dB headroom")
    print(f"Bass below 100 Hz {-result['bass_boundary_loss_db']:.1f} dB, because the wall is open; do not fill it with EQ")
    verify('driveway', result, audit_open_door_plan(result['inputs'], result), [])
    return result['indoor_spl_at_target_dba']  # what the garage plays when the driveway gets what it wants


def neighbor(source_spl_dba, time_of_day):
    section(f"Neighbor behind the fence, {time_of_day.replace('_', ' ')}")
    result = evaluate_driveway_spill(source_spl_dba=source_spl_dba, time_of_day=time_of_day, **FENCE)
    compliance, cuts = result['compliance'], result['dsp_cuts']
    print(f'Source            {source_spl_dba:.1f} dBA at 1 m')
    print(f"Distance          -{result['distance_attenuation_db']:.1f} dB")
    print(f"Fence (Maekawa)   -{result['barrier_loss_db']:.1f} dB at 1000 Hz, "
          f"-{result['low_frequency_barrier_loss_db']:.1f} dB in the bass")
    print(f"At the neighbor   {result['neighbor_spl_dba']:.1f} dBA, limit {compliance['limit_dba']:.0f} dBA, "
          f"margin {compliance['margin_db']:.1f} dB")
    print(f"Cuts              master {cuts['master_trim_db']:.1f} dB, sub {cuts['sub_trim_db']:.1f} dB")
    verify(f'neighbor, {time_of_day}', result, audit_open_door_plan(result['inputs'], result),
           [cuts['master_trim_db'], cuts['sub_trim_db']])


def noise_floor():
    section('Shop noise floor')
    result = evaluate_noise_floor(NOISE)
    print(f"Background        {result['ambient_dba']:.1f} dBA, {result['nc']['label']} ({NOISE['preset']}, an estimate)")
    print(f"With music        {result['combined_leq_dba']:.1f} dBA for {result['session_minutes']:.0f} minutes, "
          f"{result['dose_pct']:.1f} % of the NIOSH daily dose")
    verify('noise floor', result, audit_noise_plan(result), [result['recommended_trim_db']])


def shop_day():
    section('Noise dose of a shop day (NIOSH)')
    result = compute_session_exposure(SHOP_DAY)
    for item in result['segments']:
        print(f"{item['label']:<22} {item['minutes']:.0f} min at {item['level_dba']:.1f} dBA, "
              f"at the ear {item['protected_level_dba']:.1f} dBA, dose {item['protected_dose_pct']:.1f} %")
    print(f"Whole day         {result['protected_dose_pct']:.1f} % with hearing protection, {result['dose_pct']:.1f} % without")
    print(f"Pause the music   {result['pause_music_recommended']} (while loud tools run)")
    verify('shop day', result, audit_noise_plan(result), [result['recommended_trim_db']])


def main():
    print('Open door and neighbor check. Read-only: nothing is played or applied.')
    source_spl_dba = driveway()
    neighbor(source_spl_dba, 'evening')
    neighbor(source_spl_dba, 'quiet_hours')
    noise_floor()
    shop_day()

    section('Result')
    for text in failures:
        print(f'FAILED: {text}')
    print('FAIL' if failures else 'PASS: every report is genuine, nothing was applied, and no trim is a boost')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
