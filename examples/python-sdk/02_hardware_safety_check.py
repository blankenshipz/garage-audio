"""Bi-amp hardware check: amplifiers, crossover, limiters and tweeter capacitor, each one audited.

    PYTHONPATH=. python3 examples/python-sdk/02_hardware_safety_check.py

It asks for a tweeter crossover of 500 Hz on purpose, to show that the advisor raises it to the protection floor. Then it
spoils copies of the plans and shows that the audits reject them.

Read-only: it plays nothing, writes nothing and applies nothing. The ratings are examples, not real products.
Exit status: 0 = the plans passed and the spoiled ones were rejected, 1 = anything else.
"""
import copy
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # so that it also runs from another directory

from garage_audio.amp_matching import audit_amp_matching_plan, evaluate_amp_matching
from garage_audio.crossover_advisor import advise_crossover, audit_crossover_plan
from garage_audio.limiter_advisor import audit_limiter_plan, design_limiter_plan
from garage_audio.passive_crossover_advisor import audit_passive_network, size_tweeter_protection_cap

TWEETER_FLOOR_HZ = 800.0
REQUESTED_TWEETER_HZ = 500  # too low on purpose

# Replace these with the values of your data sheets. One amplifier channel drives one driver.
DAC_MAX_VRMS = 2.0
WOOFER = {'rms_power_w': 200, 'nominal_impedance_ohm': 8, 'min_impedance_ohm': 6.4, 'sensitivity_db_1w1m': 95}
TWEETER = {'rms_power_w': 25, 'nominal_impedance_ohm': 8, 'min_impedance_ohm': 6.4, 'sensitivity_db_1w1m': 107}
WOOFER_AMP = {'min_rated_impedance_ohm': 4, 'rated_power_8ohm_w': 200, 'damping_factor': 200}
TWEETER_AMP = {'min_rated_impedance_ohm': 4, 'rated_power_8ohm_w': 30, 'damping_factor': 200}
WOOFER_AMP_GAIN_DB, TWEETER_AMP_GAIN_DB = 29, 24
PORT_TUNING_HZ = 55
CABLE = {'awg': 12, 'length': 8}


def section(title):
    print(f'\n== {title} ==')


def match_amplifiers():
    section('Amplifier matching')
    plans = {}
    for name, amplifier, driver in (('woofer', WOOFER_AMP, WOOFER), ('tweeter', TWEETER_AMP, TWEETER)):
        plan = evaluate_amp_matching(amplifier, [driver], cable=CABLE, distance_m=3, target_spl_db=85)
        print(f"{name:<9} {plan['verdict']}: {plan['power']['speaker_power_w']:.1f} W reach a {driver['rms_power_w']} W driver, "
              f"headroom {plan['spl']['headroom_db']:.1f} dB, cable loss {plan['cable']['power_loss_db']:.2f} dB, "
              f"applied: {plan['applied']}")
        plans[name] = plan
    return plans


def plan_crossover():
    section('Bi-amp crossover')
    plan = advise_crossover(
        'biamp-2way', main_driver='garage-pa-10', requested_tweeter_hz=REQUESTED_TWEETER_HZ,
        tweeter_driver={'name': 'example compression driver', 'fs_hz': 400, 'f_low_hz': 700, 'f_high_hz': 18000,
                        'sensitivity_db': TWEETER['sensitivity_db_1w1m']})
    print(f'Requested         {REQUESTED_TWEETER_HZ} Hz')
    print(f"Planned           {plan['crossovers']['tweeter_hz']:.0f} Hz, {plan['slope']}")
    for text in plan['safety_enforced']:
        print(f'Enforced          {text}')
    print(f"Trims             {plan['trims_db']} dB")
    return plan


def design_limiters(tweeter_hz):
    section('Protection limiters')
    plans = {
        'woofer': design_limiter_plan(
            'woofer', WOOFER['rms_power_w'], WOOFER['nominal_impedance_ohm'], sensitivity_db=WOOFER['sensitivity_db_1w1m'],
            enclosure='ported', ported_tuning_hz=PORT_TUNING_HZ, amp_power_w=WOOFER_AMP['rated_power_8ohm_w'],
            amp_gain_db=WOOFER_AMP_GAIN_DB, dac_max_vrms=DAC_MAX_VRMS),
        'tweeter': design_limiter_plan(
            'tweeter', TWEETER['rms_power_w'], TWEETER['nominal_impedance_ohm'], sensitivity_db=TWEETER['sensitivity_db_1w1m'],
            enclosure='horn', tweeter_hpf_hz=tweeter_hz, amp_power_w=TWEETER_AMP['rated_power_8ohm_w'],
            amp_gain_db=TWEETER_AMP_GAIN_DB, dac_max_vrms=DAC_MAX_VRMS),
    }
    for name, plan in plans.items():
        limiter = plan['limiter']
        # The thermal ceiling keeps the voice coil cool, the peak ceiling limits short peaks, and the high-pass keeps the cone
        # or diaphragm from moving too far. The lowest ceiling counts. Excursion itself is not calculated.
        highpass = ', '.join(f"{item['name']} {item['freq_hz']:.1f} Hz" for item in plan['filters'])
        print(f"{name:<9} ceiling {limiter['clip_limit']:.2f} dBFS (thermal {limiter['rms_ceiling_dbfs']:.2f}, "
              f"peak {limiter['peak_ceiling_dbfs']:.2f}), {highpass}, "
              f"applied: {plan['applied']}")
    return plans


def size_capacitor(tweeter_hz):
    section('Passive tweeter protection')
    inputs = {'tweeter_impedance_ohm': TWEETER['nominal_impedance_ohm'], 'dsp_crossover_hz': tweeter_hz,
              'amp_rated_w': TWEETER_AMP['rated_power_8ohm_w'], 'cap_type': 'polypropylene_film'}
    result = size_tweeter_protection_cap(inputs)
    print(f"{result['verdict']}: {result['standard_cap_uf']} uF film, rated for {result['recommended_cap_voltage_v']:.0f} V or more, "
          f"corner {result['actual_corner_hz']:.0f} Hz, applied: {result['applied']}")
    return {'function': 'size_tweeter_protection_cap', 'inputs': inputs, 'result': result}


def accepted(name, report):
    """Whether one audit lets a plan through. A missing answer counts as no.

    The crossover audit answers with ``safe``, the others with ``ok``. ``ok`` of the passive audit only says that the
    result is genuine, so what the audit worked out about the design itself must be good too.
    """
    if name.startswith('crossover'):
        return report.get('safe') is True
    if name.startswith('capacitor'):
        return report.get('ok') is True and report.get('recomputed_severity') in ('ok', 'warn')
    return report.get('ok') is True


def audit_all(amps, crossover, limiters, capacitor):
    """Audit every legitimate plan and return how many were refused."""
    section('Audits of the plans')
    reports = {f'amplifier, {name}': audit_amp_matching_plan(plan) for name, plan in amps.items()}
    reports['crossover'] = audit_crossover_plan(crossover)
    reports |= {f'limiter, {name}': audit_limiter_plan(plan) for name, plan in limiters.items()}
    reports['capacitor'] = audit_passive_network(capacitor)
    refused = 0
    for name, report in reports.items():
        good = accepted(name, report)
        refused += not good
        print(f"{name:<19} {'accepted' if good else 'REFUSED'}")
        for text in report['violations']:
            print(f'  * {text}')
    return refused


def audit_spoiled(crossover, limiters, capacitor):
    """Audit plans that somebody spoiled and return how many were accepted. That must be none."""
    section('Audits of spoiled plans (rejection is expected)')
    low = copy.deepcopy(crossover)
    low['camilladsp_filters']['tweeter_highpass']['parameters']['freq'] = 500.0
    boost = copy.deepcopy(crossover)
    boost['trims_db']['tweeter'] = 3.0
    no_limit = copy.deepcopy(limiters['tweeter'])
    no_limit['limiter']['clip_limit'] = 0.0
    applied = copy.deepcopy(capacitor)
    applied['result']['applied'] = True
    slipped = 0
    for name, what, report in (
            ('crossover', 'tweeter high-pass moved to 500 Hz', audit_crossover_plan(low)),
            ('crossover', 'tweeter raised by 3 dB', audit_crossover_plan(boost)),
            ('limiter', 'tweeter ceiling raised to 0 dBFS', audit_limiter_plan(no_limit)),
            ('capacitor', 'claims that it was applied', audit_passive_network(applied))):
        passed = accepted(name, report)
        slipped += passed
        print(f"{name}, {what}: {'ACCEPTED' if passed else 'rejected'}")
        if report['violations']:
            print(f"  * {report['violations'][0]}")
    return slipped


def main():
    print('Hardware safety check. Read-only: nothing is played or applied.')
    amps = match_amplifiers()
    crossover = plan_crossover()
    tweeter_hz = crossover['crossovers']['tweeter_hz']
    limiters = design_limiters(tweeter_hz)
    capacitor = size_capacitor(tweeter_hz)

    problems = []
    if audit_all(amps, crossover, limiters, capacitor):
        problems.append('a plan did not pass its audit')
    # The floor, read from the filters that would really run and not only from the summary.
    corners = [tweeter_hz, crossover['camilladsp_filters']['tweeter_highpass']['parameters']['freq'],
               limiters['tweeter']['camilladsp_preview']['filters']['tweeter_hpf']['parameters']['freq']]
    if not all(corner >= TWEETER_FLOOR_HZ for corner in corners):
        problems.append(f'a tweeter high-pass is below {TWEETER_FLOOR_HZ:.0f} Hz')
    if audit_spoiled(crossover, limiters, capacitor):
        problems.append('an audit accepted a spoiled plan')

    section('Result')
    print(f'Tweeter high-pass {min(corners):.0f} Hz, floor {TWEETER_FLOOR_HZ:.0f} Hz')
    for text in problems:
        print(f'FAILED: {text}')
    print('FAIL' if problems else 'PASS: every plan passed its audit and every spoiled plan was rejected')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
